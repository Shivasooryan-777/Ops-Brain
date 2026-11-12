# Olist silver layer (Session 2.1)

The silver layer is the typed, checked version of the REAL Olist data. It lives in
`data/silver/olist_silver.duckdb` (the legacy silver database stays separate). It reads
`data/bronze/bronze.duckdb` read-only. No synthetic (Indian-style) column appears in it.

## How to run

```
.venv\Scripts\python scripts\build_olist_silver.py        # builds silver + reports/olist_silver_summary.md
.venv\Scripts\python scripts\report_split_candidates.py   # writes reports/olist_split_candidates.md
.venv\Scripts\python -m pytest
.venv\Scripts\python -m ruff check .
```

The build exits with an error (after writing the report) if any referential check finds orphans.
It stops, and commits nothing, if the row accounting or a Pandera contract fails.

## Tables

| Table | Key | Notes |
|---|---|---|
| orders | order_id | status must be one of 8 known values |
| customers | customer_id | adds `customer_region` |
| order_items | (order_id, order_item_id) | price, freight_value are DECIMAL(12,2) |
| order_payments | (order_id, payment_sequential) | payment_type not restricted (distinct values are reported) |
| order_reviews | (review_id, order_id) | review_id alone is not assumed unique |
| products | product_id | two column names fixed (see below); adds `product_category_name_english` |
| sellers | seller_id | |
| geolocation | none | no dedupe; aggregation is a later session |
| product_category_name_translation | product_category_name | |
| order_label | order_id | one row per silver order (the late label) |
| quarantine_<table> | | original text row + reason_code + reason_detail + bronze_rowid |
| quarantine_order_sequence | | every IMPOSSIBLE_SEQUENCE order |
| _row_accounting | | bronze, silver, quarantine and per-reason counts per table |
| _referential_checks | | orphan counts per link |

Column names are the original ones, except `product_name_lenght` -> `product_name_length` and
`product_description_lenght` -> `product_description_length`.

## Rules

- Missing = NULL, empty text or whitespace-only text. Missing in a nullable column is fine.
- Timestamps must be exactly `YYYY-MM-DD HH:MM:SS`, kept as given (no timezone conversion).
- Numbers are try-cast. Zip prefixes stay TEXT and must be 5 digits.
- A bad row gets ONE reason: the first failing check in this order: MISSING_REQUIRED,
  BAD_TIMESTAMP, BAD_NUMBER, BAD_ZIP, the table-specific value rule, EXACT_DUPLICATE_ROW,
  KEY_CONFLICT.
- Identical rows with the same key: the first stays, extra copies are EXACT_DUPLICATE_ROW.
  Rows with the same key but different content: ALL copies are KEY_CONFLICT. Nothing is guessed.
- Identity per table: `bronze_rows = silver_rows + quarantine_rows` (checked in code; an error
  is raised if it fails).
- Each silver table must then pass its Pandera contract (database column types, required columns
  not null, key unique, value ranges).

## Reason codes

| Code | Meaning |
|---|---|
| MISSING_REQUIRED | a required column is missing (detail = column) |
| BAD_TIMESTAMP | non-empty value that is not `YYYY-MM-DD HH:MM:SS` or not a real date/time |
| BAD_NUMBER | non-empty value that is not a valid integer/decimal/double (decimals: at most 2 decimal places) |
| BAD_ZIP | zip prefix is not 5 digits |
| UNKNOWN_STATUS | order_status is not one of the 8 known values |
| UNKNOWN_STATE | state is not one of the 27 state codes |
| NEGATIVE_VALUE | a number is below its allowed minimum (price, freight, payment_value, installments >= 0; order_item_id, payment_sequential >= 1; product measures >= 0) |
| SCORE_OUT_OF_RANGE | review_score is not an integer from 1 to 5 |
| OUT_OF_BRAZIL_BOUNDS | latitude/longitude outside the Brazil box in `config.py` (our assumption) |
| EXACT_DUPLICATE_ROW | an extra identical copy of a key |
| KEY_CONFLICT | same key, different content (all copies) |

## The late label (`order_label`)

Rule 6.1: delivered DATE strictly after promised DATE = late; same date = on time; time of day is
ignored. The rule is written once, in SQL, in `src/opsbrain/olist/labels.py`; the tests run the
same SQL. Exclusion reasons, first match wins: EXCLUDED_CANCELED / EXCLUDED_UNAVAILABLE (by status,
even with a delivered date), IMPOSSIBLE_SEQUENCE (delivered earlier than purchase or than carrier
hand-over, by full timestamp), OUTCOME_UNKNOWN (created, approved, invoiced, processing, shipped),
DELIVERED_NO_DATE, MISSING_PROMISED_DATE. Otherwise label_status = LABELED.

IMPOSSIBLE_SEQUENCE orders stay in silver `orders` (so item links stay intact) but are left out of
the label population and listed in `quarantine_order_sequence`.

**`days_late` is a label-side value. It can NEVER be a feature.**

## The pretend clock (`src/opsbrain/clock.py`)

`PretendClock(now)` needs an explicit `now` (no default). An event exactly at `now` counts as
already happened. In flight = purchased at or before `now`, not delivered by `now`, and status not
canceled/unavailable. **Stated limit:** Olist has no cancellation timestamp, so canceled and
unavailable orders are always excluded from "in flight" using the final status. This is a small,
honest approximation. No new module reads the real clock (a test scans the source).

## Reviews

Review text is free text from outside: treat it as untrusted data in later phases. Reviews are
known only AFTER delivery, so they can never be model inputs at checkpoint A or B.

## Not done here (by design)

No features, model, ontology or leakage test. No cut date is chosen: `reports/olist_split_candidates.md`
only shows counts; the owner chooses. Orphans, if any, are reported and never dropped; the owner
decides how to handle them. The seller human review list is not used.

Assumptions are recorded in `docs/decisions.md`.
