"""What each Olist silver table looks like: columns, types, required columns, keys and value rules.

This file is DATA. The generic code in silver.py reads it, so every rule lives in one place.
"""

from dataclasses import dataclass, field

from opsbrain import config
from opsbrain.olist import regions

# Every quarantine reason code, in the fixed order the checks run (first failing check wins).
REASON_CODES = [
    "MISSING_REQUIRED",
    "BAD_TIMESTAMP",
    "BAD_NUMBER",
    "BAD_ZIP",
    "UNKNOWN_STATUS",
    "UNKNOWN_STATE",
    "NEGATIVE_VALUE",
    "SCORE_OUT_OF_RANGE",
    "OUT_OF_BRAZIL_BOUNDS",
    "EXACT_DUPLICATE_ROW",
    "KEY_CONFLICT",
]

ORDER_STATUSES = [
    "delivered", "shipped", "canceled", "unavailable",
    "invoiced", "processing", "created", "approved",
]  # fmt: skip

# column kind -> SQL type in the silver table
SQL_TYPES = {
    "text": "VARCHAR",
    "zip": "VARCHAR",
    "ts": "TIMESTAMP",
    "int": "INTEGER",
    "dec": "DECIMAL(12,2)",
    "double": "DOUBLE",
}


@dataclass
class Col:
    source: str  # column name in bronze
    name: str  # column name in silver (usually the same)
    kind: str  # text, zip, ts, int, dec or double
    required: bool = False


@dataclass
class TableSpec:
    name: str  # silver table name
    bronze: str  # bronze table name
    cols: list
    key: list = field(default_factory=list)  # silver column names; empty = no key, no dedupe
    rules: list = field(default_factory=list)  # (SQL condition on silver columns, code, detail)
    derived: list = field(default_factory=list)  # (SQL expression using alias v, name, SQL type)
    join: str = ""  # optional extra JOIN text, alias of the typed rows is v


def _c(name, kind="text", required=False, source=None):
    return Col(source or name, name, kind, required)


def _min_rules(minimums: dict) -> list:
    """NEGATIVE_VALUE rules: column below its allowed minimum."""
    return [(f"{col} < {low}", "NEGATIVE_VALUE", col) for col, low in minimums.items()]


STATES = regions.states_sql_list()

TRANSLATION = TableSpec(
    "product_category_name_translation",
    "product_category_name_translation",
    [
        _c("product_category_name", required=True),
        _c("product_category_name_english", required=True),
    ],
    key=["product_category_name"],
)

CUSTOMERS = TableSpec(
    "customers",
    "olist_customers_dataset",
    [
        _c("customer_id", required=True),
        _c("customer_unique_id", required=True),
        _c("customer_zip_code_prefix", "zip", True),
        _c("customer_city", required=True),
        _c("customer_state", required=True),
    ],
    key=["customer_id"],
    rules=[(f"customer_state NOT IN ({STATES})", "UNKNOWN_STATE", "customer_state")],
    derived=[(regions.region_case_sql("v.customer_state"), "customer_region", "VARCHAR")],
)

SELLERS = TableSpec(
    "sellers",
    "olist_sellers_dataset",
    [
        _c("seller_id", required=True),
        _c("seller_zip_code_prefix", "zip", True),
        _c("seller_city", required=True),
        _c("seller_state", required=True),
    ],
    key=["seller_id"],
    rules=[(f"seller_state NOT IN ({STATES})", "UNKNOWN_STATE", "seller_state")],
)

PRODUCT_NUMBERS = [
    ("product_name_length", "product_name_lenght"),
    ("product_description_length", "product_description_lenght"),
    ("product_photos_qty", "product_photos_qty"),
    ("product_weight_g", "product_weight_g"),
    ("product_length_cm", "product_length_cm"),
    ("product_height_cm", "product_height_cm"),
    ("product_width_cm", "product_width_cm"),
]
PRODUCTS = TableSpec(
    "products",
    "olist_products_dataset",
    [_c("product_id", required=True), _c("product_category_name")]
    + [_c(new, "double", False, old) for new, old in PRODUCT_NUMBERS],
    key=["product_id"],
    rules=_min_rules({new: 0 for new, _ in PRODUCT_NUMBERS}),
    derived=[("t.product_category_name_english", "product_category_name_english", "VARCHAR")],
    join="LEFT JOIN product_category_name_translation t "
    "ON v.product_category_name = t.product_category_name",
)

ORDERS = TableSpec(
    "orders",
    "olist_orders_dataset",
    [
        _c("order_id", required=True),
        _c("customer_id", required=True),
        _c("order_status", required=True),
        _c("order_purchase_timestamp", "ts", True),
        _c("order_approved_at", "ts"),
        _c("order_delivered_carrier_date", "ts"),
        _c("order_delivered_customer_date", "ts"),
        _c("order_estimated_delivery_date", "ts"),
    ],
    key=["order_id"],
    rules=[
        (
            "order_status NOT IN (" + ", ".join(f"'{s}'" for s in ORDER_STATUSES) + ")",
            "UNKNOWN_STATUS",
            "order_status",
        )
    ],
)

ORDER_ITEMS = TableSpec(
    "order_items",
    "olist_order_items_dataset",
    [
        _c("order_id", required=True),
        _c("order_item_id", "int", True),
        _c("product_id", required=True),
        _c("seller_id", required=True),
        _c("shipping_limit_date", "ts", True),
        _c("price", "dec", True),
        _c("freight_value", "dec", True),
    ],
    key=["order_id", "order_item_id"],
    rules=_min_rules({"order_item_id": 1, "price": 0, "freight_value": 0}),
)

PAYMENTS = TableSpec(
    "order_payments",
    "olist_order_payments_dataset",
    [
        _c("order_id", required=True),
        _c("payment_sequential", "int", True),
        _c("payment_type", required=True),
        _c("payment_installments", "int", True),
        _c("payment_value", "dec", True),
    ],
    key=["order_id", "payment_sequential"],
    rules=_min_rules({"payment_sequential": 1, "payment_installments": 0, "payment_value": 0}),
)

REVIEWS = TableSpec(
    "order_reviews",
    "olist_order_reviews_dataset",
    [
        _c("review_id", required=True),
        _c("order_id", required=True),
        _c("review_score", "int", True),
        _c("review_comment_title"),
        _c("review_comment_message"),
        _c("review_creation_date", "ts", True),
        _c("review_answer_timestamp", "ts"),
    ],
    key=["review_id", "order_id"],
    rules=[("review_score NOT BETWEEN 1 AND 5", "SCORE_OUT_OF_RANGE", "review_score")],
)

GEOLOCATION = TableSpec(
    "geolocation",
    "olist_geolocation_dataset",
    [
        _c("geolocation_zip_code_prefix", "zip", True),
        _c("geolocation_lat", "double", True),
        _c("geolocation_lng", "double", True),
        _c("geolocation_city", required=True),
        _c("geolocation_state", required=True),
    ],
    key=[],  # no key, no dedupe: aggregation is a later session
    rules=[
        (
            f"geolocation_lat NOT BETWEEN {config.BRAZIL_LAT_MIN} AND {config.BRAZIL_LAT_MAX}",
            "OUT_OF_BRAZIL_BOUNDS",
            "geolocation_lat",
        ),
        (
            f"geolocation_lng NOT BETWEEN {config.BRAZIL_LNG_MIN} AND {config.BRAZIL_LNG_MAX}",
            "OUT_OF_BRAZIL_BOUNDS",
            "geolocation_lng",
        ),
    ],
)

# Build order matters: the translation table must exist before products.
SPECS = [
    TRANSLATION,
    CUSTOMERS,
    SELLERS,
    PRODUCTS,
    ORDERS,
    ORDER_ITEMS,
    PAYMENTS,
    REVIEWS,
    GEOLOCATION,
]
SPEC_BY_NAME = {s.name: s for s in SPECS}


def silver_columns(spec: TableSpec) -> list:
    """(name, SQL type) for every column of the silver table, derived columns last."""
    cols = [(c.name, SQL_TYPES[c.kind]) for c in spec.cols]
    return cols + [(name, sql_type) for _, name, sql_type in spec.derived]
