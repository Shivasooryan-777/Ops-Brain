# Ontology (Session 2.2)

The ontology says what things exist (objects), how they connect (links), where an order is in
its life (stages) and which actions may be proposed (actions). Code: `src/opsbrain/ontology/`.
Nothing here executes an action or writes data.

## Objects (`objects.py`)

Pydantic v2 models, all `frozen=True` (immutable) and `extra="forbid"` (unknown fields are an
error). Every field exists in the Olist silver layer. There are no review fields.

| Object | Fields |
|---|---|
| Order | order_id, customer_id, status (text), purchase_ts, approved_ts, estimated_delivery_ts |
| Customer | customer_id, customer_unique_id, zip_prefix, city, state, region |
| Seller | seller_id, zip_prefix, city, state |
| Product | product_id, category, category_english, weight_g, length_cm, height_cm, width_cm |
| Shipment | order_id, carrier_ts, delivered_ts, carrier_ts_valid |

`carrier_ts_valid` is False only when the carrier timestamp is earlier than the purchase (the 2.1
report found such orders). A missing carrier timestamp gives True.

## Stages (`stages.py`)

`OrderStage`: NOT_YET_PLACED, PLACED (= checkpoint A), WITH_COURIER (= checkpoint B), DELIVERED,
CANCELED. `stage_of(order, shipment, clock)` uses a `PretendClock` only. The first match wins:

1. purchase after now -> NOT_YET_PLACED (first, whatever the status)
2. status canceled or unavailable -> CANCELED
3. delivered timestamp has happened -> DELIVERED
4. carrier timestamp present, valid and has happened -> WITH_COURIER
5. otherwise PLACED

An event exactly at now counts as happened; a purchase exactly at now is PLACED (or CANCELED, if
its final status is canceled or unavailable).

The purchase time is checked BEFORE the status: the final status of an order that has not been
placed yet would be future information.

**Limit:** Olist has no cancellation timestamp, so CANCELED uses the FINAL status, for orders
purchased on or before now. An order that was canceled later still shows as CANCELED at an earlier
pretend now (as long as it was already purchased).

## Links (`links.py`)

| Link | From -> To | Cardinality | Join keys |
|---|---|---|---|
| order_customer | Order -> Customer | many to one | orders.customer_id = customers.customer_id |
| order_products | Order -> Product | many to many (via order_items) | orders.order_id = order_items.order_id; order_items.product_id = products.product_id |
| order_sellers | Order -> Seller | many to many (via order_items) | orders.order_id = order_items.order_id; order_items.seller_id = sellers.seller_id |
| order_shipment | Order -> Shipment | one to one | the shipment is built from the order's own timestamps |
| seller_orders | Seller -> Order | one to many (via order_items) | sellers.seller_id = order_items.seller_id; order_items.order_id = orders.order_id |

Read-only helpers load objects from `olist_silver.duckdb` (each call opens it read-only and closes
it): `get_order`, `get_customer`, `get_seller`, `get_products_for_order`, `get_shipment`,
`get_orders_of_seller`. An unknown id returns `None` (an empty list for the two list helpers).

## Actions (`actions.py`)

Exactly four actions (`ActionName`), three roles (`Role`: analyst, ops_manager, admin).

| Action | Allowed stage | Extra input | Effect (recorded, never executed here) |
|---|---|---|---|
| flag_order_for_review | PLACED | none | the order is flagged for review, with the reason |
| nudge_seller | PLACED | none | a nudge to the seller of the order, with the reason |
| warn_customer | WITH_COURIER | none | a late-delivery warning to the customer, with the reason |
| offer_compensation | WITH_COURIER | amount_brl (Decimal, > 0, at most 2 decimals) | a compensation offer, with the reason |

These stage rules are exactly business rule 6.5. No action is allowed at NOT_YET_PLACED, DELIVERED
or CANCELED.

Roles: proposer roles = {ops_manager, admin}; approver roles = {ops_manager, admin}; the analyst
has neither. `cannot_self_approve = True` is declared in the registry; enforcement is Phase 3.

Inputs: every action needs `order_id` (non-empty text) and `reason` (non-empty, at most 500
characters). Outer spaces are removed first. Unknown extra fields are rejected.

`validate_action_request(action_name, params, stage, role)` returns a `ValidatedActionRequest` or
raises, checking in this order: `UnknownActionError`, `StageNotAllowedError`,
`RoleNotAllowedError`, then the pydantic validation error for bad inputs. It only validates.

**Not done here (open for Phase 3):** the final shape of `amount_brl`, a compensation cap check,
approval, expiry, dry-run and the audit log.

## Return-risk proxy label (`return_risk.py`, Curveball 2, Session 4.4b)

`return_risk_proxy(order, shipment, clock) -> bool` is a PROXY for return risk, not a return
(Olist has no returns field). It is True only if `stage_of(order, shipment, clock)` is CANCELED
(final status canceled or unavailable, purchased on or before now) AND `approved_ts` has happened
by the pretend clock (an approval exactly at now counts); otherwise False. It uses only
`Order.status`, `Order.approved_ts`, `Order.purchase_ts` and the existing stage rule.

It is a LABEL (an outcome), never an input to a decision about an in-flight order. It adds no
field to `Order` (`objects.py` is unchanged), no action, no tool and no data. It carries the same
limit as the CANCELED stage: there is no cancellation timestamp, so the final status is used.
Definition and limits: `docs/return_risk_definition.md`.
