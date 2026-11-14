# Operations policy (Session 2.4)

How the v2 model of record (static-calibrated probability `p_static` of `pred_A_v2` / `pred_B_v2`)
becomes measured operations. Results are in `reports/olist_ops_report.md`; the limits are in
`docs/limits.md`. Nothing here retrains anything. Code: `src/opsbrain/model/` (`costs`, `policies`,
`ops_eval`, `ops_data`, `fairness`, `stress`, `serving`, `report_ops`).

## Cost grounding

Settings are in `configs/ops_costs.toml` (loaded with `tomllib`, checked by a strict pydantic
model: unknown keys are an error, numbers must be positive). They are **assumptions**:
`false_alarm_cost` (the effort of one unnecessary flag, 1.0) and `unhappy_customer_cost` (one unhappy
customer costs 20 flags). The cost of a missed late order is **derived from the data**, never typed:

1. Take LABELED orders delivered strictly before `TRAIN_CUT` (so no TEST information).
2. Use ONE review per order: the latest `review_creation_date` (ties: latest
   `review_answer_timestamp`, then smallest `review_id`). Orders without a review are left out and
   counted.
3. Unhappy = review score <= `unhappy_score_max` (2).
4. `delta = P(unhappy | late) - P(unhappy | on time)`; `missed_late_cost = delta x unhappy_customer_cost`.
   If delta is not positive the code stops with an error.

This is an **association**: it does not prove that lateness caused the low score.

## Why p* = false_alarm / (false_alarm + missed_late)

Suppose an order has a calibrated probability p of being late. If we flag it and it is on time (chance
1 - p) we pay one false alarm. If we do not flag it and it is late (chance p) we pay the missed-late
cost. Flagging is cheaper when `(1 - p) x false_alarm <= p x missed_late`, which rearranges to
`p >= false_alarm / (false_alarm + missed_late)`. That number is p*. It is only the best rule when
the probabilities are calibrated, which drift weakens (see the report, section 6).

## The three policies

The decision day of an order is the calendar date of its checkpoint time (purchase date at
checkpoint A, carrier hand-over date at B). Ties in a ranking are broken by `order_id` ascending.

- **P1 threshold:** flag if `p >= p*`.
- **P2 top N per day:** each decision day flag the N highest-risk orders (all if the day has fewer
  than N). N is 10, 25 or 50; 25 is the headline.
- **P3 threshold with a cap:** each day flag the top N among the orders with `p >= p*`.

References: FLAG_NONE, FLAG_ALL, RANDOM at the same daily volume (exact expected values, no random
numbers) and the naive baseline ranked the same way. Cost of a policy =
`false_alarm x FP + missed_late x (FN + (1 - rescue_rate) x TP)`; saving = FLAG_NONE cost minus policy
cost. Precision = late share among flagged; recall = share of late orders flagged; false-alarm rate =
share of on-time orders flagged.

## Capacity

Business rule 6.6: a team handles a limited number of flags per day, so the report gives precision
among the top N per day and the lift over the late rate. P1 can flag more than N on a busy day; P3
shows what a cap does.

## Rescue rate and the upper bound

`rescue_rate = 1.0` means every flagged late order is rescued. **That is an upper bound**: business
rule 6.6b says we cannot prove that actions reduce lateness. The report also shows 0.5 and 0.25. All
results are shown at half and double each cost (9 combinations) and the report states whether each
policy beats FLAG_NONE, the naive baseline and random in all of them.

## Uncertainty

95% intervals for precision, recall and saving use a **day-block bootstrap**: whole days are
resampled with replacement (1000 repetitions, seed 42, both in `config.py`). Fairness proportions use
Wilson intervals.

## Fairness method and how to read it

Tables by `customer_region` and by `customer_state` (states with at least 300 TEST orders, plus AL,
the top late-rate category in training) for A and B at P2 (primary) and P1 (counts only). Real
lateness differs by region (distance is a legitimate input, rule 6.9), so different flag rates are
expected; the checks that matter are the calibration gap and the error rates. The "notable" mark
(ratio to the all-orders value outside [0.8, 1.25] AND at least 1,000 TEST orders) is a reading-aid
heuristic, not a fairness proof. **Nothing here proves the model is "fair".**

## Black Friday method

Windows (decision days, inclusive, all inside TEST): before 2017-11-01 to 2017-11-19, Black Friday
window 2017-11-20 to 2017-11-30, after 2017-12-01 to 2017-12-31, plus the day 2017-11-24. The report
gives quality, policy numbers with day-block intervals, medians of the time features, a daily table
from 2017-11-15 to 2017-12-05 and the in-flight load at `DEMO_NOW`. It confirms from silver that
2017-11-24 is the busiest purchase day.

## Single-order scoring and explanations

`serving.score_order(order_id, checkpoint)` reads the order's row from the feature table (read-only),
builds the model matrix with the saved category maps and returns `p_raw`, `p_static` and the top 5
features. Contributions come from LightGBM (`pred_contrib`) and add up to the raw score; calibrated
contributions are the raw ones times the Platt slope, the Platt intercept goes into the base value.
**A contribution is not a cause.** An order without a feature row raises `OrderNotScoredError`
(with the exclusion reason if there is one).

## How to run

```
.venv\Scripts\python scripts\fingerprint_features.py > data\tmp\fp_features_before.txt
.venv\Scripts\python scripts\fingerprint_model_outputs.py > data\tmp\fp_models_before.txt
.venv\Scripts\python scripts\run_ops_report.py          # report, 5 charts, cost-curve CSVs, docs/limits.md
.venv\Scripts\python scripts\benchmark_one_order.py     # reports/olist_one_order_speed.md
.venv\Scripts\python scripts\explain_order.py <order_id> --checkpoint B
.venv\Scripts\python -m pytest
.venv\Scripts\python -m ruff check .
.venv\Scripts\python -m ruff format --check .
```
Run both fingerprint scripts again at the end: the outputs must be identical to the "before" files.
