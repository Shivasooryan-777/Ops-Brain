# Model (Session 2.3)

One LightGBM classifier for checkpoint A (order placed) and one for checkpoint B (handed to the
courier), calibrated with Platt scaling, measured honestly against the naive baseline. Code:
`src/opsbrain/model/` (`splits`, `signal`, `train`, `calibrate`, `evaluate`, `artifacts`,
`predictions`, `report`, plus `metrics` and `settings`).

## How to run

```
.venv\Scripts\python scripts\build_features.py          # Session 2.2: features and frames
.venv\Scripts\python scripts\run_signal_diagnostics.py  # reports/olist_feature_signal.md (before training)
.venv\Scripts\python scripts\train_models.py            # models, predictions, charts, model report
.venv\Scripts\python -m pytest
.venv\Scripts\python -m ruff check .
```

Outputs: `data/models/` (model_A.txt, model_B.txt, model_card_A.json, model_card_B.json),
`data/silver/olist_predictions.duckdb` (pred_A, pred_B), `reports/olist_model_report.md`,
`reports/olist_feature_signal.md`, `reports/figures/*.png`. Both input databases are opened
read-only. `scripts/fingerprint_features.py` proves the feature database did not change.

## Split roles (strict time order, never random)

| Role | Rule | Used for |
|---|---|---|
| FIT | frame split TRAIN and delivered before FIT_CUT (2017-10-01) | fitting the trees |
| VALID | frame split TRAIN and delivered on or after FIT_CUT (October 2017) | early stopping, then the static calibrator |
| TEST | frame split TEST (purchased from 2017-11-01 up to 2018-09-01) | measuring only |
| NEITHER | frame split NEITHER | nothing (they straddle a cut) |

The delivered timestamp is label-side information. It is used only to assign roles and is never a
model input. The model that is saved and evaluated is the one fit on FIT (it is NOT refit on
FIT + VALID).

## Model

Inputs are exactly FEATURES_A or FEATURES_B (`model/settings.py`); no meta column, no label, no
status, no synthetic column. `build_model_matrix` raises if any other column is passed. Text
features become categoricals whose category list comes from FIT rows only (stored in the model
card); values never seen in FIT become missing. Booleans are 0/1. NULL stays NULL; nothing is
imputed.

One fixed parameter set (`LGBM_PARAMS`): learning rate 0.03, 15 leaves, min child samples 100,
feature fraction 0.8, bagging fraction 0.8 with frequency 1, L2 10, min data per group 100,
cat_smooth 20, binary log-loss, seed 42, deterministic, force row-wise, 4 CPU threads. Up to 2000
trees with early stopping (100 rounds) on VALID. No hyperparameter search, no class weighting, and
no TEST or NEITHER row is used for any choice. CPU only. No pickle or joblib: models are saved in
LightGBM's text format and the cards are JSON.

## Calibration

**Static: Platt scaling.** An unpenalised logistic regression of the outcome on the model's raw
score (log-odds), fitted on VALID rows only. Two numbers (intercept, slope) are stored in the model
card. It was chosen because it is simple, has only two parameters (VALID is small), keeps the
ranking unchanged (the slope is positive), and is easy to explain.

**Rolling experiment (R).** For each TEST purchase month from 2017-12 to 2018-08 a new Platt
calibrator is fitted on the raw scores of TEST/NEITHER rows delivered in
[max(month start - 60 days, TRAIN_CUT), month start): only labels delivered strictly before the
month starts. With fewer than 100 late or fewer than 100 on-time orders in that window the static
calibrator is used and the month is flagged. November 2017 uses the static calibrator only. The
test suite flips every label delivered on or after a month's start and requires the calibrator to
be identical.

Calibration metrics: expected calibration error (10 equal-frequency bins), calibration slope and
intercept (logistic regression of the outcome on the log-odds of the prediction; ideal 1 and 0),
and reliability tables.

## New sellers

There is no special model for them. A new seller has `seller_n_prior = 0`, `seller_has_history =
false` and NULL history rates (the explicit "no history" value from Session 2.2); LightGBM handles
the NULLs. They are reported on their own line in the seller-history bucket table (0, 1-9, 10-49,
50+ prior orders).

## Honest limits

- **Drift.** The late rate and the network features shift a lot between the training period and
  the test period (see the PSI table in `reports/olist_feature_signal.md`). A model fit on the
  earlier months is scored on later months with different delays.
- **Small calibration set.** The static calibrator uses only the VALID rows (October 2017) and
  is fitted on a period that differs from the test period.
- **B is scored on a slightly easier subset.** Checkpoint B leaves out orders without a valid
  carrier time; compare A and B only on the common test set.
- **No tuning on TEST.** One parameter set; TEST was only measured.
- **History attribution rule.** An order's late outcome counts for every seller on the order;
  the seller history features describe the primary seller only.
- **Final-status limit.** The label and the history use the final order status and full
  timestamps (Session 2.2).
- Feature importance (LightGBM gain) is not causation.
- The rolling calibrator uses TEST-period labels that were already known before each month starts.
  That is the point of the experiment, but it means rolling-calibrated numbers are not "TEST was
  never used": they use earlier TEST labels only.

## Version 2 (Session 2.3b): no network features

**What changed.** v2 is the same model with TWO features removed from the model inputs:
`network_recent_n_30d` (recent delivery volume) and `network_recent_late_rate_30d`. They are in
`DROPPED_IN_V2` (`model/settings.py`); `FEATURES_A_V2` and `FEATURES_B_V2` are the v1 lists minus
those names, in the same order. The feature tables and frames still contain the two columns; v2
simply does not select them. `build_model_matrix` rejects any column outside the chosen variant's
list. One code path serves both variants (a `variant` argument, default `"v1"`); retraining v1 with
the shared code reproduces the v1 files byte for byte (a test checks it).

**Why.** The v1 diagnostics showed that TEST AUC fell far below FIT and VALID, and that these two
marketplace-wide features shifted massively between FIT and TEST. They describe the calendar, not
the order, so they cannot generalise to a different period. Nothing else was removed: the seller
history features stay because they are properties of the seller.

**Post-hoc disclosure.** v2 is a POST-HOC change, made after the v1 drift diagnostics were seen.
The owner decided, before seeing any v2 TEST result, that v2 is the model of record whatever its
TEST numbers turn out to be. v1 results stay in `reports/olist_model_report.md` for comparison.

**What stays unchanged.** Roles (FIT, VALID, TEST, NEITHER), the fixed LightGBM parameter set,
early stopping on VALID, Platt calibration on VALID, the seed, categories from FIT only. No
hyperparameter, window or feature-subset search.

**Rolling recalibration.** The 2.3 full-Platt rolling recalibration is NOT adopted (it harmed
ranking and did not repair the drift); it stays documented as a negative result. Session 2.3b
adds a diagnostic of why (R1: the monthly Platt slope; a slope of zero or below reverses the
ranking inside that month) and ONE declared alternative (R2: intercept-only; the slope stays the
static Platt slope and only the intercept is re-estimated each month by maximum likelihood with a
Newton iteration). R2 is adopted only under a fixed rule, written before any v2 TEST result was
seen: for BOTH checkpoints, on TEST rows purchased from 2017-12 on, ECE(R2) < ECE(static) AND log
loss(R2) < log loss(static) AND AUC(R2) >= AUC(static) - 0.005. The verdict is in
`reports/olist_model_report_v2.md`. TEST data informs only this one decision.

**Files.** `data/models/model_A_v2.txt`, `model_B_v2.txt`, `model_card_A_v2.json`,
`model_card_B_v2.json` (the cards add `variant`, `dropped_features` and a post-hoc note); tables
`pred_A_v2` and `pred_B_v2` in `data/silver/olist_predictions.duckdb` (the v1 columns plus
`p_rolling_r2` and `rolling_r2_fallback`); `reports/olist_model_report_v2.md`; six PNG files
`reports/figures/v2_*.png`. v1 files and tables are never modified.

**How to run.**

```
.venv\Scripts\python scripts\fingerprint_model_outputs.py > data\tmp\model_outputs_before.txt
.venv\Scripts\python scripts\fingerprint_features.py > data\tmp\fingerprint_before.txt
.venv\Scripts\python scripts\train_models_v2.py
.venv\Scripts\python scripts\fingerprint_model_outputs.py   # must equal the "before" output
.venv\Scripts\python scripts\fingerprint_features.py        # must equal the "before" output
```

**Limits.** v2 is a post-hoc change; TEST was also used for the single R2 adoption decision;
absolute probabilities are still unreliable while the late rate drifts, so use the scores mainly
for ranking.
