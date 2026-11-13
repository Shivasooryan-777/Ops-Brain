"""The feature name lists. A feature table has EXACTLY these columns, in this order."""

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
