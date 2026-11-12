"""Pandera contracts for the Olist silver tables: the SECOND guard after the build.

Checks: column types (in the database), required columns not null, key unique, value ranges.
A failed contract raises ContractError with a clear message and the build stops.
"""

import pandera.pandas as pa

from opsbrain import config
from opsbrain.olist import regions
from opsbrain.olist.labels import EXCLUSION_REASONS
from opsbrain.olist.tables import ORDER_STATUSES, SPECS, silver_columns


class ContractError(Exception):
    """A silver table breaks its data contract."""


# pandas column type for each SQL type (decimals are read as DOUBLE for the range checks)
PANDERA_TYPES = {
    "VARCHAR": pa.String,
    "TIMESTAMP": pa.DateTime,
    "INTEGER": pa.Int32,
    "DECIMAL(12,2)": pa.Float,
    "DOUBLE": pa.Float,
}

# Extra value checks, by table and column.
RANGE_CHECKS = {
    "orders": {"order_status": pa.Check.isin(ORDER_STATUSES)},
    "customers": {
        "customer_zip_code_prefix": pa.Check.str_matches(r"^[0-9]{5}$"),
        "customer_state": pa.Check.isin(regions.STATES),
        "customer_region": pa.Check.isin(list(config.BRAZIL_REGIONS)),
    },
    "sellers": {
        "seller_zip_code_prefix": pa.Check.str_matches(r"^[0-9]{5}$"),
        "seller_state": pa.Check.isin(regions.STATES),
    },
    "order_items": {
        "order_item_id": pa.Check.ge(1),
        "price": pa.Check.ge(0),
        "freight_value": pa.Check.ge(0),
    },
    "order_payments": {
        "payment_sequential": pa.Check.ge(1),
        "payment_installments": pa.Check.ge(0),
        "payment_value": pa.Check.ge(0),
    },
    "order_reviews": {"review_score": pa.Check.in_range(1, 5)},
    "products": {
        name: pa.Check.ge(0)
        for name in (
            "product_name_length",
            "product_description_length",
            "product_photos_qty",
            "product_weight_g",
            "product_length_cm",
            "product_height_cm",
            "product_width_cm",
        )
    },
    "geolocation": {
        "geolocation_zip_code_prefix": pa.Check.str_matches(r"^[0-9]{5}$"),
        "geolocation_lat": pa.Check.in_range(config.BRAZIL_LAT_MIN, config.BRAZIL_LAT_MAX),
        "geolocation_lng": pa.Check.in_range(config.BRAZIL_LNG_MIN, config.BRAZIL_LNG_MAX),
    },
}


def _schema_for(spec) -> pa.DataFrameSchema:
    """Build the Pandera schema for one silver table from its spec."""
    required = {c.name for c in spec.cols if c.required}
    checks = RANGE_CHECKS.get(spec.name, {})
    columns = {}
    for name, sql_type in silver_columns(spec):
        columns[name] = pa.Column(
            PANDERA_TYPES[sql_type],
            checks=checks.get(name),
            nullable=name not in required and name != "customer_region",
        )
    return pa.DataFrameSchema(columns, unique=spec.key or None, strict=True)


def _check_database_types(con, spec) -> None:
    """The column types stored in the database must be the ones the spec says."""
    found = dict(
        con.execute(
            "SELECT column_name, data_type FROM information_schema.columns "
            "WHERE table_name = ? AND table_catalog = current_database()",
            [spec.name],
        ).fetchall()
    )
    for name, sql_type in silver_columns(spec):
        if found.get(name) != sql_type:
            raise ContractError(
                f"{spec.name}.{name}: expected type {sql_type}, found {found.get(name)}"
            )


def _read_frame(con, spec):
    """Read a silver table into pandas; DECIMAL columns come as DOUBLE (for range checks)."""
    parts = []
    for name, sql_type in silver_columns(spec):
        parts.append(
            f'CAST("{name}" AS DOUBLE) AS "{name}"' if "DECIMAL" in sql_type else f'"{name}"'
        )
    return con.execute(f'SELECT {", ".join(parts)} FROM "{spec.name}"').df()


def validate_table(con, spec) -> None:
    """Validate one silver table. Raises ContractError if anything is wrong."""
    _check_database_types(con, spec)
    try:
        _schema_for(spec).validate(_read_frame(con, spec), lazy=True)
    except pa.errors.SchemaErrors as error:
        failures = error.failure_cases.head(5).to_string()
        raise ContractError(f"Contract failed for silver table {spec.name}:\n{failures}") from error


def validate_silver(con) -> None:
    """Validate all nine silver tables."""
    for spec in SPECS:
        validate_table(con, spec)


def validate_labels(con) -> None:
    """order_label: one row per silver order, known statuses and reasons, consistent label fields."""
    frame = con.execute("SELECT * FROM order_label").df()
    schema = pa.DataFrameSchema(
        {
            "order_id": pa.Column(pa.String, nullable=False),
            "label_status": pa.Column(pa.String, pa.Check.isin(["LABELED", "EXCLUDED"])),
            "exclusion_reason": pa.Column(
                pa.String, pa.Check.isin(EXCLUSION_REASONS), nullable=True
            ),
        },
        unique=["order_id"],
        strict=False,
    )
    try:
        schema.validate(frame, lazy=True)
    except pa.errors.SchemaErrors as error:
        raise ContractError(f"Contract failed for order_label:\n{error.failure_cases}") from error
    n_orders = con.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
    if len(frame) != n_orders:
        raise ContractError(f"order_label has {len(frame)} rows but silver orders has {n_orders}")
    bad = con.execute(
        "SELECT COUNT(*) FROM order_label WHERE (label_status = 'LABELED') "
        "!= (exclusion_reason IS NULL) OR (label_status = 'LABELED') != (is_late IS NOT NULL)"
    ).fetchone()[0]
    if bad:
        raise ContractError(f"order_label has {bad} rows with inconsistent label fields")
