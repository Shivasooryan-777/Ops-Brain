# Discovery: Ops Brain

One page. It says who the system is for, what problem it addresses, how success is measured, and
what it does not do. The customer is FICTIONAL: a made-up online marketplace operations team. The
orders come from the public Olist dataset (real, anonymised, Brazil, 2016 to 2018). No real
business has used this system.

## Customer

A fictional online marketplace. Its operations team watches orders that are on their way to
customers. Their information sits in separate files (orders, sellers, deliveries) that disagree
with each other in format and spelling.

## Pain

1. Nobody can quickly answer: "Which orders will probably arrive late, and what should we do
   about it?"
2. The team can only look at a limited number of orders per day, so they need a ranked list, not
   a long one.
3. Exports from the older system change shape without warning, and a silent change would give
   wrong answers.

## Stakeholders and roles

The permission matrix is enforced in code (see `docs/safety_design.md`), not by instructions to
the assistant.

| Role | What this person does | What the system lets them do |
|---|---|---|
| analyst | Looks at orders and risk rankings | Read data only. Cannot propose or approve anything, and cannot see the audit log |
| ops_manager | Decides what to do about risky orders | Read data, propose an action, approve or reject another person's proposal, view the audit log. Never approves their own proposal |
| admin | Looks after users and access | Everything an ops_manager can do, plus managing users. Also cannot approve their own proposal |

## Success metric

**Precision among the top N orders flagged per day** (business rule 6.6): of the N orders the
system flags each day, how many were really late. N is a setting in `configs/ops_costs.toml`
(the values 10, 25 and 50, with 25 as the default, are recorded in `docs/decisions.md`). The
report is `reports/olist_ops_report.md`.

Calibration limits, stated honestly: the model is better at ranking orders than at giving exact
probabilities. `docs/limits.md` says the probabilities drift over time and under-predict during
drift, so a risk number is a place in a ranking and not a promise. Costs (a false alarm, a missed
late order, an unhappy customer) are assumptions and are shown at half and double.

## Constraints

- Free tools only. A free-tier hosted language model for the assistant.
- A small laptop. No GPU is used and none is needed.
- No Docker or containers.
- Nothing is written to drive C:. The project lives only on drive D:.
- Only public Olist data and our own fake data may be sent to the hosted model.
- The owner runs all version control. Agents never do.

## Out of scope

- Real actions on real sellers or customers. Executing an action only writes a record in our own
  tables. No outside system is contacted.
- Proof that the actions reduce lateness (limit 1 below).
- Real customer data, a live deployment, many users at the same time.
- Using the synthetic Indian-style data as an input to the prediction model.
- Returns. Olist has no returns field (see `docs/return_risk_definition.md`).

## Limits stated openly

These are the four limits of master document section 6.10 and business rule 6.10:

1. We cannot prove actions reduce lateness.
2. Cost values are assumptions, shown with a sensitivity range.
3. The core data is Brazilian and from 2016 to 2018.
4. The Indian layer is synthetic.

## Open items

- **Real user or business to test with: [OPEN], not yet recorded.** No real person or business
  has used the system. This is the biggest possible upgrade.
- Confirmation of the free-tier language model provider's current terms: not yet recorded.
