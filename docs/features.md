# Features (Session 2.2)

Two prediction checkpoints (business rule 6.3):

- **Checkpoint A** = the order is placed. checkpoint_ts = purchase timestamp.
- **Checkpoint B** = the seller hands the order to the carrier. checkpoint_ts = order_delivered_carrier_date.

Code: `src/opsbrain/model/features.py` (DuckDB SQL). Name lists: `src/opsbrain/model/settings.py`.
Database: `data/silver/olist_features.duckdb` (tables zip_centroid, features_A, features_B,
feature_exclusions, frame_A, frame_B). Build with `scripts/build_features.py`, report in
`reports/olist_feature_summary.md`.

## How to run

```
.venv\Scripts\python scripts\build_features.py   # features + frames + feature summary report
.venv\Scripts\python scripts\run_baseline.py     # naive baseline report
.venv\Scripts\python -m pytest
.venv\Scripts\python -m ruff check .
```

## Rules

- One row per order. A feature table has exactly META_COLUMNS (order_id, checkpoint_ts, purchase_ts,
  primary_seller_id) + FEATURES_X, in the order of `settings.py`. Nothing else.
- Feature tables are label-free: no is_late, days_late, status, review or delivered timestamp of
  the order itself. The only label-side data used is the history of OTHER orders (below).
- Every silver order is either a feature row or a row in `feature_exclusions` (checkpoint,
  order_id, reason_code). The identity "silver orders = feature rows + exclusions" is checked in
  code. One reason per order, first match wins: NO_ITEMS, NOT_HANDED_OVER (B only: no carrier
  timestamp), CARRIER_BEFORE_PURCHASE (B only: carrier earlier than purchase).
- Canceled and unavailable orders are NOT excluded here (status is never used). Label exclusion
  happens in the frames.
- Missing product attributes stay NULL. Nothing is imputed.

## Checkpoint A features (all known at purchase)

| Feature | Definition | Why it is known at purchase |
|---|---|---|
| purchase_dow | ISO day of week, 1 (Monday) to 7 | the purchase time is the checkpoint |
| purchase_hour | hour 0 to 23 as given, no timezone conversion | same |
| promised_days | promised date minus the purchase DATE, whole days | the promise is shown at checkout (assumed never changed) |
| n_items, n_distinct_products, n_sellers | counts over the order's items | the basket is fixed at purchase |
| total_price, total_freight | sums of item price and freight_value (BRL) | shown at checkout |
| freight_ratio | total_freight / (total_price + total_freight); NULL if the denominator is 0 | derived from the two above |
| total_weight_g | sum of item product weights; NULL if ANY item has no weight | product catalogue (static) |
| total_volume_cm3 | sum of length x height x width per item; NULL if ANY item lacks a measure | product catalogue (static) |
| main_category | English category of the highest-priced item (ties: smallest order_item_id), else Portuguese, else 'unknown' | product catalogue (static) |
| customer_state, customer_region | from the customer record and the region map in config.py | the delivery address is given at checkout |
| seller_state | state of the PRIMARY seller | the seller is chosen at purchase |
| same_state, same_region | customer state / region equals the primary seller's | derived |
| distance_km | haversine distance (earth radius 6371.0 km) between the customer zip-prefix centroid and the primary seller's zip-prefix centroid; NULL if either centroid is missing | static locations |
| payment_type_main | payment type with the largest summed payment_value (ties: alphabetical) | payment is assumed chosen at checkout |
| n_payment_methods | number of distinct payment types | same |
| max_installments | largest payment_installments | same |
| seller_n_prior | count of history orders of the primary seller delivered STRICTLY BEFORE the checkpoint | the outcome was already known |
| seller_prior_late_rate | late count / seller_n_prior; NULL when seller_n_prior is 0 | same |
| seller_has_history | seller_n_prior >= 1 | same |
| seller_prior_mean_delay_days | mean over those orders of (delivered date minus promised date, in days; negative = early); NULL when there are none | same |
| network_recent_n_30d | count of ALL history orders delivered in [t - 30 days, t) | same |
| network_recent_late_rate_30d | their late rate; NULL below 30 orders | same |

The primary seller of an order is the seller with the largest sum of item price in that order
(ties: seller_id ascending). `zip_centroid` holds one row per zip prefix: the MEDIAN latitude and
longitude over all valid silver geolocation rows, plus n_points.

## Checkpoint B features

Every A feature (static ones identical; the seller history and network features are recomputed at
the B time) plus four B-only features, each known at or before the carrier timestamp:

| Feature | Definition | Why it is known at checkpoint B |
|---|---|---|
| handover_delay_days | (carrier_ts - purchase_ts) in days, decimal | the carrier time is the checkpoint |
| approval_delay_hours | (order_approved_at - purchase_ts) in hours, decimal. NULL if approval is missing OR later than carrier_ts | an approval after the hand-over would not be known yet |
| handover_vs_limit_days | (carrier_ts - the LATEST shipping_limit_date of the order's items) in days; positive = after the deadline | the deadline is set at purchase |
| remaining_days_to_promise | promised date minus the carrier DATE, whole days | derived from the promise and the checkpoint |

## As-of history (no peeking, rule 6.4)

- History population: orders with label_status LABELED in `order_label`, with their delivered
  timestamp, is_late and days_late.
- For a checkpoint time t only history orders with delivered timestamp STRICTLY BEFORE t count. An
  event exactly at t is NOT included.
- Seller history: every history order in which the seller appears on ANY item counts for that
  seller (a multi-seller order counts once for each of its sellers).
- Network history: all history orders delivered in [t - 30 days, t): the start is inclusive, the
  end is exclusive.
- Method: per distinct delivered time (ties added up first), cumulative sums, then an ASOF join.
  The brute-force test recomputes 300 random orders per checkpoint the slow way and requires exact
  agreement.

## Frames and split

`frame_A` / `frame_B` = feature table joined to the label: META + FEATURES + `is_late` + `split`.
Only LABELED orders are in a frame. No days_late, status or delivered timestamp is in a frame.

| split | rule |
|---|---|
| TRAIN | delivered strictly before TRAIN_CUT (2017-11-01) |
| TEST | purchased on or after TRAIN_CUT and before TEST_END_EXCLUSIVE (2018-09-01) |
| NEITHER | everything else (for example purchased before the cut but delivered on or after it). These rows stay in the frame but are never used for training or testing. |

## Leakage tests

- Column whitelist: each feature table's columns equal META + FEATURES_X exactly; STRICT name
  check with no exceptions (no column name may contain status, is_late, days_late, review,
  delivered or label); no synthetic (Indian-layer) column.
- Time-travel test: for checkpoints A and B and hide-after times 2017-06-01, 2017-11-01 and
  2018-03-01, a copy of silver with everything after T hidden is rebuilt (labels too) and every
  feature of every order whose checkpoint is at or before T must be identical.
- Negative control: deliberately leaky builders (an order's own delivery time; a seller history that
  includes later orders) must be caught by the same harness.
- Brute-force history check (above).

## Limits (state these openly)

- Static attributes (customer and seller location, product attributes, zip centroids) are assumed
  not to change over time. The promised delivery date is assumed known at purchase and never changed.
- Payment is assumed chosen at checkout.
- The label (and so the history) uses the final order status and full timestamps; see
  `docs/decisions.md`. The effect is tiny and the time-travel test found no difference.
- Seller history is computed for the primary seller only.
- Purchase hour has no timezone conversion.
