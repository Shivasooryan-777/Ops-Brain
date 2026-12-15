# Glossary (plain words)

The terms the README and the other docs use. Short on purpose. Where a number is mentioned, its
source is named.

## The business

- **FDE (Forward Deployed Engineer):** an engineer who builds solutions directly with and for a
  customer. This project is a simulated customer engagement (`docs/discovery.md`).
- **In flight:** an order that was purchased, has not been delivered yet, and is not canceled. Which
  orders are in flight depends on the pretend clock (`docs/ontology.md`).
- **Checkpoint A / checkpoint B:** the two moments when the system predicts. A is when the order is
  placed (earliest warning, least information). B is when the seller hands the order to the courier
  (more information, less time to act) (`docs/business_rules.md`, 6.3).
- **Late:** an order whose delivered date is after the promised date. "Late" means a promise was
  broken, not that the order was slow (`docs/business_rules.md`, 6.1).

## The data

- **Bronze:** raw data kept untouched, loaded as it came.
- **Silver:** cleaned, trusted data, built from bronze (`docs/olist_silver.md`).
- **Quarantine:** a holding area for records that broke a rule, with the reason recorded. Every row
  is counted: clean, quarantined or dropped duplicate (`docs/cleaning_rules.md`).
- **Data contract (data check):** a written rule the data must obey, enforced automatically. If a
  file changes shape, the pipeline stops instead of giving wrong answers
  (`docs/curveballs/curveball_1_schema_change.md`).
- **Ontology:** a clear map of the business: the things (orders, sellers), how they connect, and
  what you may do to them (`docs/ontology.md`).
- **Pretend clock:** a fake "now" so historical data can behave like live data. No business logic
  may read the real date (`docs/business_rules.md`, 6.2).
- **Synthetic legacy layer:** the messy, Indian-style export that this project invented. It is used
  for the data-cleaning story and is never an input to the risk model (`docs/legacy_layer.md`).

## The model

- **Leakage (peeking):** accidentally letting the model see information from the future, which
  makes test results look falsely good. The no-peeking rule forbids it (`docs/business_rules.md`,
  6.4).
- **Calibration:** checking that a "70% risk" really is late about 70% of the time
  (`docs/model.md`).
- **Platt scaling:** the simple two-number calibration used here (`docs/model.md`).
- **Drift:** the late rate and the data change over time, so a model fitted on earlier months can
  be less reliable on later months (`docs/limits.md`).
- **AUC:** a number between 0 and 1 for how well a score ranks late orders above on-time ones.
  0.5 is no better than chance (`docs/limits.md` gives the project's values).

## The assistant and the controls

- **Typed tool:** one of the fixed functions the assistant is allowed to call, with checked
  arguments. The assistant has seven and nothing else (`docs/tools.md`).
- **Proposal:** a request for an action ("warn this customer"). The assistant can only create a
  proposal. A different authorised person must approve it (`docs/safety_design.md`).
- **Idempotency:** doing something twice has the same effect as doing it once. Approving the same
  proposal twice executes the action once.
- **Audit log:** a permanent record of who did what and when (`docs/safety_design.md`).
- **Hash chain:** each log entry carries a fingerprint of the one before it, so tampering shows. It
  shows tampering reliably only if the latest fingerprint was written down outside the database.
- **Prompt injection:** hiding instructions inside data to trick an AI (`docs/attack_scenarios.md`).

## The measuring

- **Golden set:** the fixed set of 60 questions with known correct answers, used to score the
  assistant (`docs/golden_set.md`).
- **Strict accuracy:** correct answers plus correct refusals, divided by the questions that did not
  end in a provider error. A fallback counts as not correct (`docs/decisions.md`, Session 4.1).
- **Wilson interval:** a range for a rate that is honest about small counts. "50 of 60" is
  reported with a range, not as a single number (`docs/decisions.md`, Session 4.1).
- **Curveball:** a planned surprise (a schema change, a new requirement, an attack) used to test
  how the system adapts, each with a short write-up (`docs/curveballs/`).
- **Dry run:** an evaluation run with a scripted fake model. Its report is labelled "do not cite"
  (`docs/decisions.md`, Session 4.1b).
