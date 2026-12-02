# Return risk: the proxy definition and its limits (Session 4.4b)

## In plain words

Olist has no returns field. So "return risk" here is a **proxy for return risk, not a return**.

`return_risk_proxy(order, shipment, clock)` (code: `src/opsbrain/ontology/return_risk.py`) says
**True** for an order that, at the pretend clock's now:

1. has been purchased (purchase on or before now), **and**
2. has the final status `canceled` or `unavailable` (the existing CANCELED stage of `stage_of`),
   **and**
3. had its payment approved by then (`approved_ts` on or before now; an approval exactly at now
   counts).

Everything else is **False**: orders that are placed, with the courier or delivered; orders not
yet purchased at now; orders with no approval time; orders whose approval comes after now.

In one sentence: *the payment was confirmed, but the order never completed.*

## What it is used for

It is a **label** (an outcome), the same kind of thing as the late label. It is never an input to
a decision about an order that is still in flight, and no tool, model, feature or action reads
it. The pretend clock is a bound parameter; the real date is never read.

## Checks against the session spec (S1)

| Check | Result |
|---|---|
| (a) only columns already used by the ontology getters | `Order.status`, `Order.approved_ts`, `Order.purchase_ts` (all loaded by `get_order`), plus the shipment times already used by `stage_of` |
| (b) no review, payment, zip, customer_id, is_late or other forbidden key part | none is used (a test reads the code of the label and checks) |
| (c) no synthetic Indian-layer field (including any RTO status) | none is used |
| (d) no peeking at the future | only as an outcome label with the as-of guard above; see limit 1 |
| (e) called a proxy | named `return_risk_proxy` everywhere; "a proxy for return risk, not a return" |

## Limits (stated openly)

1. **No cancellation timestamp.** Olist records only the FINAL status. An order that was canceled
   after the pretend now still counts as canceled at that now, as long as it was purchased and
   approved by then. This is the same accepted limit as the CANCELED stage of `stage_of`
   (docs/ontology.md, decisions 2.2b).
2. **A cancellation is not a return.** A real return happens after delivery. This proxy only
   says "the order failed after payment was confirmed". It cannot see a customer who received the
   goods and sent them back.
3. **Canceled orders with a delivered date.** Session 1.1 recorded a small number of orders with
   status `canceled` that also have a delivered date (docs/decisions.md). They are the closest
   thing in the data to a real return, but they are too few to rely on. `stage_of` checks the
   status before the delivery, so they are CANCELED and the label can be True for them. This is a
   documented limit; no test hard-codes their number.
4. **Not validated.** Nobody has checked that this proxy goes together with real returns. It is a
   placeholder label, not evidence.

## Finding: a new ACTION cannot be absorbed by the ontology alone

The requirement could also be met by a new action such as `flag_return_risk`. Reading the code
and tests in step 1 showed that this cannot be done inside the ontology. The option was NOT built,
so these items were found by reading, not measured by the footprint tool:

- **B1.** `tests/test_ontology_actions.py::test_exactly_four_actions_and_three_roles` asserts the
  exact set of four action names.
- **B2.** `tests/test_ontology_actions.py::test_full_matrix` reads a hand-written dict of four
  allowed stages, so a fifth action raises a KeyError there.
- **B3.** `tests/support_workflow.py` has the same four-entry dict, and `tests/test_approvals.py`
  builds its stale-proposal cases from it when the module is imported, so that whole test module
  would fail to collect.
- **B4.** `tests/test_proposals.py` loops over every action and reads the same dict.
- **B5.** The approval code in `store` executes each action by writing its own field of the
  `order_overlay` table, so a new action needs a `store` change and probably an app-database
  schema change.
- **B6.** The agent's `propose_action` tool takes its action list from the registry, so a new
  action would change the model's tool surface without any agent file being edited, and the tool
  description text (which names the four actions) would be out of date.
- **B7.** Business rule 6.5 lists exactly which actions are allowed at each stage, and
  docs/ontology.md says the registry equals rule 6.5. A new action is a business-rule decision
  for the owner.

## Month 2 options (not built)

- A new typed action (for example `flag_return_risk`) after an owner decision on rule 6.5 (B7),
  with the `store` effect and overlay field (B5), the test updates (B1 to B4) and an accepted
  tool-surface change (B6).
- Until then, a human can use the existing `flag_order_for_review` (PLACED stage) with the reason
  text; the existing overlay field does not tell return risk apart from lateness.
- A return-risk model would need a real outcome (a returns or refunds feed with a timestamp),
  inputs known at the checkpoint (no-peeking rule 6.4), a time-based split and its own
  calibration and cost settings. Training on this proxy would mostly learn "orders that get
  canceled", which is a different question.
- A read-only typed tool that counts proxy cases as of the pretend clock, with the limits above
  as a caveat text.
