# Typed tools (Session 3.3, fixed in 3.3b)

Code: `src/opsbrain/agent/` (`tool_types.py`, `data_access.py`, `asof.py`, `tools.py`,
`dispatcher.py`). Demo: `scripts/demo_tools.py`. No language model is used in this session.

The assistant (Session 3.4) may call ONLY these seven tools, and only through
`run_tool(conn, clock, user_id, tool_name, raw_args, deps)`. `tool_catalog()` lists them (name,
description, permission, JSON input schema with `additionalProperties: false`) in this order.

## How every call works

1. Unknown tool name: `error` / `unknown_tool`, logged.
2. Permission checked in code with `authorize` (the user id comes from the CALLER, never from the
   arguments). A denial: `refused` / `permission_denied`; authorize logs it (one entry).
3. Arguments validated by a frozen Pydantic model with `extra="forbid"`: any unknown field (for
   example `user_id`, `role`, `token`) or a bad value gives `error` / `invalid_arguments` with the
   field problems in plain words, logged.
4. The tool runs. A workflow refusal: `refused` with the workflow's own code. Anything unexpected:
   `error` / `internal_error` with a generic message; the log keeps only the error's type name.
5. Exactly ONE audit entry per call (`tool_call` with subject = tool name, inputs = the validated
   arguments, result = `{status, reason_code, row_count, sources, data_sha256}`; the rows themselves
   are never logged). For `propose_action` the workflow writes the entry itself
   (`proposal_created` or `proposal_refused`).
6. Fail closed: if the entry cannot be written, the answer is `error` / `audit_unavailable` and no
   data. No log, no answer.

`run_tool` never raises: every failure becomes a ToolResult.

## The ToolResult

| Field | Meaning |
|---|---|
| tool | the tool name |
| status | `ok` (a real answer; zero rows is fine), `cannot_answer` (a valid request the data cannot answer), `refused` (permission or business rule), `error` (bad arguments, unknown tool, audit unavailable, unexpected failure) |
| as_of | the pretend now, ISO text with seconds |
| data | the answer (only for `ok`), JSON-native values only |
| sources | where the answer came from: `{kind: duckdb_table / model / function, name, detail}`; never empty for `ok` |
| row_count | number of rows (or 1 for a single object) |
| notes | plain-language caveats |
| reason_code, message | for every status except `ok` |

"I cannot answer" is a CORRECT result and is never replaced by a guess.

## Output field inventory (what may be sent to the hosted model in Session 3.4)

Only these fields ever leave a tool, at most `TOOL_MAX_ROWS` (50) rows per call. No whole tables,
no secrets, no customer ids, no payments, no reviews, no zip codes, no delivery time, no final
status, no late flag.

| Tool | data fields |
|---|---|
| search_orders | `total_matching`, `returned`, `rows[]` of {`order_id`, `stage`, `purchase_time`, `promised_delivery_date`, `customer_state`} |
| get_order | `order_id`, `stage`, `purchase_time`, `promised_delivery_date`, `customer_state`, `handover_time` (null until it has happened), `seller_ids`, `item_count`, `order_value_brl` (text with 2 decimals, null without items), `days_until_promised` |
| get_seller_stats | `seller_id`, `seller_state`, `delivered_orders`, `late_orders`, `late_rate` (null without history), `no_history` |
| get_risk_score | `order_id`, `stage`, `checkpoint`, `model_version`, `probability_late` (4 decimals), `top_contributions[]` of {`feature`, `contribution`}, `contribution_units` |
| list_inflight_orders | `total_matching`, `counts_by_stage` {`PLACED`, `WITH_COURIER`}, `rows[]` of the same summary fields as search_orders |
| top_risky_orders | `stage`, `checkpoint`, `model_version`, `candidates`, `scored`, `unscored`, `unscored_reasons`, `rows[]` of {`rank`, `order_id`, `probability`, `stage`, `checkpoint`, `customer_state`} (`scored` + `unscored` = `candidates`) |
| propose_action | `notice`, `executed` (always false), `proposal_id`, `status`, `action_name`, `order_id`, `stage_at_proposal`, `proposed_by`, `expires_in_hours` |

Plus, for every result: `tool`, `status`, `as_of`, `sources`, `row_count`, `notes`, `reason_code`,
`message`.

## The tools

### 1 search_orders  [read_data]
- Purpose: find orders by customer state, seller and/or purchase date range.
- Arguments: `customer_state` (two uppercase letters), `seller_id`, `purchased_on_or_after` (date),
  `purchased_before` (date, exclusive), `limit` (1 to 50, default 20). At least ONE of the four
  filters is required (no table dumps). Filters combine with AND.
- Data: `olist_silver.orders`, `customers` (state only), `order_items` (seller filter); stage from
  `stage_of`, view from `asof.order_view`.
- As-of: only orders purchased on or before the pretend now; newest first (purchase time
  descending, order id ascending); stage is computed for the RETURNED rows only and is not a filter.
- Cannot answer: none (zero matches is `ok` with 0 rows).
- Notes: `CANCEL_NOTE` only when at least one returned order is CANCELED.
- Example: `{"total_matching": <n>, "returned": <k>, "rows": [{"order_id": "...", "stage": "DELIVERED", ...}]}`

### 2 get_order  [read_data]
- Purpose: one order as known at the pretend now.
- Arguments: `order_id`.
- Data: the ontology getters `get_order`, `get_shipment`, `get_customer`; `order_items` for sellers,
  item count and value (price + freight_value).
- As-of: hand-over time only once it has happened (and only if it is not earlier than the purchase);
  never the delivery time, the final status or the late flag.
- Cannot answer: `order_not_found`; `not_placed_yet` (purchased after the pretend now; the message
  reveals nothing about the order).
- Notes: `CANCEL_NOTE` only when the order is CANCELED.
- Example: `{"order_id": "...", "stage": "WITH_COURIER", "handover_time": "...", "order_value_brl": "<x.xx>", ...}`

### 3 get_seller_stats  [read_data]
- Purpose: a seller's delivery history as of now.
- Arguments: `seller_id`.
- Data: `sellers` (state only), the existing late label `order_label` (LABELED orders, `is_late`),
  `order_items` (an order counts for every seller on it, as in the seller features).
- As-of: only orders delivered STRICTLY before the pretend now.
- No minimum-history threshold exists in the feature code, so none is applied; `no_history` is true
  when the count is 0 and the late rate is then null (never 0).
- Cannot answer: `seller_not_found`.
- Example: `{"seller_id": "...", "delivered_orders": <n>, "late_orders": <k>, "late_rate": <k/n>, "no_history": false}`

### 4 get_risk_score  [read_data]
- Purpose: the probability that an in-flight order will be late.
- Arguments: `order_id`.
- Data: the model of record (v2) only. PLACED: checkpoint A; WITH_COURIER: checkpoint B. Inside
  the code the probability is the precomputed calibrated probability if one exists, else the same
  model scores the order now; both are the same model output. The result never says which (see
  "As-of limits"). Sources: `model_A_v2` / `model_B_v2` (calibrated probability of being late,
  model of record) and `model_A_v2_contributions` / `model_B_v2_contributions`. The top 5
  contributions are calibrated log-odds; a contribution is not a cause.
- Cannot answer: `order_not_found`, `not_placed_yet`, `order_not_in_flight` (DELIVERED or CANCELED),
  `no_prediction_available` (the model has no feature row for the order).
- Notes: `RISK_CAVEAT` always; `CHECKPOINT_A_CAVEAT` when checkpoint A is used.

### 5 list_inflight_orders  [read_data]
- Purpose: the orders in flight (PLACED or WITH_COURIER) at now.
- Arguments: `stage` (PLACED or WITH_COURIER), `customer_state`, `limit` (1 to 50, default 20).
- Method: a read-only SQL pre-filter gives a SUPERSET (purchased on or before now and not delivered
  by now); `stage_of` decides each candidate (it drops, for example, canceled orders). Counts are over
  ALL matching orders; rows are newest first.
- Cannot answer: none.
- Notes: `CANCEL_NOTE` always.

### 6 top_risky_orders  [read_data]
- Purpose: the n in-flight orders of one stage most likely to be late.
- Arguments: `stage` (default WITH_COURIER), `n` (1 to 50, default 10), `customer_state`.
- Method: the candidates are defined ONLY by `stage_of` at now (never by whether a label or a
  precomputed prediction exists). Each is scored with the matching checkpoint's model of record.
  Orders the model cannot score (no feature row, for example orders without items) are counted in
  `unscored` with their reason and left out of the ranking (owner decision); `scored` counts the
  ranked candidates, so `scored` + `unscored` = `candidates` = the list_inflight_orders count of that
  stage. Ranking: probability (4 decimals) descending, order id ascending. A and B are never mixed.
- Notes: `RISK_CAVEAT`; `CHECKPOINT_A_CAVEAT` for PLACED; `CANCEL_NOTE` always.

### 7 propose_action  [propose_action]
- Purpose: PROPOSE one action; nothing is ever executed by this tool.
- Arguments: `action_name` (flag_order_for_review, nudge_seller, warn_customer, offer_compensation),
  `order_id`, `reason` (1 to 500 characters after trimming), `amount_brl` (decimal text, at most 2
  decimals; only for offer_compensation).
- Data: `store.proposals.propose_action` with the production order lookup and the approval policy
  (stage rules 6.5, compensation cap, one pending per order and action, expiry).
- Cannot answer: `order_not_found`, `not_placed_yet` (checked before the workflow is called).
- Refused: the workflow codes unchanged, for example `stage_not_allowed`,
  `compensation_cap_exceeded`, `duplicate_pending`, `invalid_input`.
- The result says "PROPOSAL ONLY: nothing has been done. A different authorised human must approve
  it before anything happens." It shows `expires_in_hours` (the policy TTL), not a future time.

## Caveat texts (in code: `agent/tools.py`)

- RISK_CAVEAT: "Probabilities are model estimates. When late deliveries are rising they
  under-predict, so use the ranking rather than the absolute percentage."
- CHECKPOINT_A_CAVEAT: "Checkpoint A (order just placed) is an early but weak flag; checkpoint B
  (handed to the courier) is the operating checkpoint."
- CANCEL_NOTE: "This dataset has no cancellation date, so orders marked canceled or unavailable are
  shown as CANCELED from the moment of purchase and are never counted as in flight, even if the
  cancellation happened after the pretend date. In-flight counts can therefore be lower than what
  the company would have seen on that date." Always on list_inflight_orders and top_risky_orders;
  on get_order and search_orders only when at least one returned order is CANCELED.

## As-of rules

`asof.order_view` is the ONE function that builds every order view. It drops or nulls any time
later than the pretend now, never shows the delivery time, the final status, the late flag or review
data, and treats an order purchased after now as not existing (`not_placed_yet`). The only value
allowed in the future is the promised delivery date: `FUTURE_OK_FIELDS = {"promised_delivery_date"}`.
A test scans every output at DEMO_NOW and 10 days earlier for dates later than `as_of`.

## As-of limits

1. **Canceled orders (read in `ontology/stages.py`, not changed).** `stage_of` checks "purchase
   after now -> NOT_YET_PLACED" first, then "final status canceled or unavailable -> CANCELED". So
   for ANY pretend date on or after the purchase, an order whose FINAL status is canceled or
   unavailable is CANCELED, even if at that date it was still open and was only canceled later
   (Olist has no cancellation timestamp). Such an order is never counted as in flight, never gets a
   risk score, and shows stage CANCELED in search and get_order. This uses later knowledge and is
   the REMAINING known future-knowledge limit of the tools; the results say so with `CANCEL_NOTE`.
2. **How a score was obtained is hidden (fixed in Session 3.3b).** Precomputed scores exist only for
   orders whose outcome became known later, so saying whether a score was precomputed or computed
   live would reveal whether the order's outcome became known later. The tool output, the sources,
   the notes, the catalog and the audit log therefore never say it (no `score_source`, no
   stored/live counts). Both ways give the same model output (checked to 1e-9 in Session 2.4), and
   the candidates never depend on it. The split is visible to the owner only through the demo script
   (`SilverDataAccess.score_provenance`, which no tool calls).
3. **Seller history uses the final label.** `order_label` excludes orders by their final status, so
   a delivered order that is excluded for a later reason is not counted (small; see docs/limits.md).
4. **Static attributes.** Customer state, seller state and the promised date are taken as unchanging
   (Olist keeps one value).
5. **Invalid hand-over times** (earlier than the purchase) are never shown, matching `stage_of`,
   which ignores them.

## Honest limits

- Precomputed predictions exist only for orders whose outcome became known later, so the model
  scores the other in-flight orders on the spot; `top_risky_orders` reports how many were scored and
  how many could not be scored, never which way.
- The late rate of a seller with few delivered orders is noisy; the count is always shown.
- The model's absolute probabilities under-predict during drift (docs/limits.md, item 5): use the
  ranking.
- `top_risky_orders` scores every candidate without a stored row live, which takes seconds to tens of
  seconds on the real data.
