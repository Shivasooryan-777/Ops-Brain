"""The feature name lists. A feature table has EXACTLY these columns, in this order."""

from opsbrain import config

# Columns that identify the row. They are not model inputs.
META_COLUMNS = ["order_id", "checkpoint_ts", "purchase_ts", "primary_seller_id"]

# Everything known at purchase time (checkpoint A).
FEATURES_A = [
    # order timing
    "purchase_dow",
    "purchase_hour",
    # the promise
    "promised_days",
    # contents
    "n_items",
    "n_distinct_products",
    "n_sellers",
    "total_price",
    "total_freight",
    "freight_ratio",
    "total_weight_g",
    "total_volume_cm3",
    "main_category",
    # location
    "customer_state",
    "customer_region",
    "seller_state",
    "same_state",
    "same_region",
    "distance_km",
    # payment
    "payment_type_main",
    "n_payment_methods",
    "max_installments",
    # seller history as of the checkpoint
    "seller_n_prior",
    "seller_prior_late_rate",
    "seller_has_history",
    "seller_prior_mean_delay_days",
    # network drift as of the checkpoint
    "network_recent_late_rate_30d",
    "network_recent_n_30d",
]

# Checkpoint B: all of A (history and network recomputed at the B time) plus these.
B_ONLY_FEATURES = [
    "handover_delay_days",
    "approval_delay_hours",
    "handover_vs_limit_days",
    "remaining_days_to_promise",
]
FEATURES_B = FEATURES_A + B_ONLY_FEATURES

FEATURES_BY_CHECKPOINT = {"A": FEATURES_A, "B": FEATURES_B}

# The features that are numbers (used for the min / median / max report).
CATEGORICAL_FEATURES = [
    "main_category",
    "customer_state",
    "customer_region",
    "seller_state",
    "payment_type_main",
]
BOOLEAN_FEATURES = ["same_state", "same_region", "seller_has_history"]


def feature_columns(checkpoint: str) -> list:
    """META_COLUMNS + the features of checkpoint 'A' or 'B'."""
    return META_COLUMNS + FEATURES_BY_CHECKPOINT[checkpoint]


def numeric_features(checkpoint: str) -> list:
    skip = set(CATEGORICAL_FEATURES) | set(BOOLEAN_FEATURES)
    return [f for f in FEATURES_BY_CHECKPOINT[checkpoint] if f not in skip]


# STRICT rule: no feature column name may CONTAIN any of these texts (plain substring match,
# no exceptions).
FORBIDDEN_SUBSTRINGS = ["status", "is_late", "days_late", "review", "delivered", "label"]


# ---------------------------------------------------------------- LightGBM (Session 2.3)
# ONE fixed parameter set. No search. No class weighting. CPU only, deterministic.
LGBM_PARAMS = {
    "objective": "binary",
    "metric": "binary_logloss",
    "learning_rate": 0.03,
    "num_leaves": 15,
    "min_child_samples": 100,
    "feature_fraction": 0.8,
    "bagging_fraction": 0.8,
    "bagging_freq": 1,
    "lambda_l2": 10.0,
    "min_data_per_group": 100,
    "cat_smooth": 20,
    "seed": config.MODEL_SEED,
    "deterministic": True,
    "force_row_wise": True,
    "num_threads": config.MODEL_THREADS,
    "verbose": -1,
}
MAX_TREES = 2000  # upper limit; early stopping on the VALID rows decides the real number
EARLY_STOPPING_ROUNDS = 100

# The four roles of a frame row (see model/splits.py).
ROLES = ["FIT", "VALID", "TEST", "NEITHER"]


# ---------------------------------------------------------------- Variant v2 (Session 2.3b)
# POST-HOC change, made after the v1 drift diagnostics were seen: the two marketplace-wide
# network features describe the calendar, not the order, and shifted massively between FIT and
# TEST. v2 removes them from the MODEL INPUTS only (feature tables and frames keep them).
DROPPED_IN_V2 = ("network_recent_n_30d", "network_recent_late_rate_30d")
FEATURES_A_V2 = [f for f in FEATURES_A if f not in DROPPED_IN_V2]
FEATURES_B_V2 = [f for f in FEATURES_B if f not in DROPPED_IN_V2]

VARIANTS = ("v1", "v2")
FEATURES_BY_VARIANT = {
    "v1": {"A": FEATURES_A, "B": FEATURES_B},
    "v2": {"A": FEATURES_A_V2, "B": FEATURES_B_V2},
}
V2_VARIANT_NAME = "v2_no_network_features"
V2_NOTE = (
    "v2 is a POST-HOC change made after the v1 drift diagnostics were seen: the two network "
    "features were removed from the model inputs. It is the model of record by owner decision, "
    "whatever its TEST numbers are."
)


def model_features(checkpoint: str, variant: str = "v1") -> list:
    """The model input feature list of a checkpoint and variant ('v1' or 'v2')."""
    if variant not in FEATURES_BY_VARIANT:
        raise ValueError(f"Unknown variant: {variant!r}")
    return FEATURES_BY_VARIANT[variant][checkpoint]
