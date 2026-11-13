"""The time-travel harness: proves that features never use information from after their checkpoint.

Idea: make a COPY of silver in which everything after the time T is hidden, rebuild the labels
and the features on the copy, and check that every feature of every order whose checkpoint is at
or before T is IDENTICAL to the value built from the full data. If a feature used later
information, the hidden data would change it.
"""

from dataclasses import dataclass, field
from datetime import datetime

from opsbrain.olist import labels
from opsbrain.store.db import attach_read_only, get_connection

# Tables that are copied unchanged (static information).
STATIC_TABLES = ["customers", "sellers", "products", "geolocation"]
FLOAT_TOLERANCE = 1e-9


@dataclass
class TimeTravelResult:
    hide_after: datetime
    checkpoint: str
    n_compared: int = 0
    n_mismatches: int = 0
    examples: list = field(default_factory=list)


def _lit(moment: datetime) -> str:
    return f"TIMESTAMP '{moment.strftime('%Y-%m-%d %H:%M:%S')}'"


def make_hidden_copy(src_db, dst_db, hide_after: datetime) -> None:
    """Write a copy of silver in which everything after `hide_after` is hidden.

    - orders purchased after T are removed (and their items and payments);
    - approval, carrier and delivered timestamps later than T become NULL;
    - reviews created after T are dropped;
    - the promised date and the static tables are kept;
    - order_label is REBUILT with the production label SQL.
    """
    t = _lit(hide_after)
    con = get_connection(dst_db)
    try:
        attach_read_only(con, src_db, "src")
        for name in STATIC_TABLES:
            con.execute(f'CREATE OR REPLACE TABLE "{name}" AS SELECT * FROM src."{name}"')
        hide = lambda col: f"CASE WHEN {col} > {t} THEN NULL ELSE {col} END"
        con.execute(
            f"""
            CREATE OR REPLACE TABLE orders AS
            SELECT order_id, customer_id, order_status, order_purchase_timestamp,
                   {hide("order_approved_at")} AS order_approved_at,
                   {hide("order_delivered_carrier_date")} AS order_delivered_carrier_date,
                   {hide("order_delivered_customer_date")} AS order_delivered_customer_date,
                   order_estimated_delivery_date
            FROM src.orders WHERE order_purchase_timestamp <= {t}
            """
        )
        for name in ("order_items", "order_payments"):
            con.execute(
                f'CREATE OR REPLACE TABLE "{name}" AS SELECT * FROM src."{name}" '
                "WHERE order_id IN (SELECT order_id FROM orders)"
            )
        con.execute(
            "CREATE OR REPLACE TABLE order_reviews AS SELECT * FROM src.order_reviews "
            f"WHERE review_creation_date <= {t} AND order_id IN (SELECT order_id FROM orders)"
        )
        labels.build_label_tables(con)
    finally:
        con.close()


def _same(a, b) -> bool:
    """NULL equals NULL; floats equal within 1e-9; everything else exactly equal."""
    if a is None or b is None:
        return a is None and b is None
    if isinstance(a, float) or isinstance(b, float):
        return abs(a - b) <= FLOAT_TOLERANCE
    return a == b


def compare_features(full_db, copy_db, checkpoint, hide_after, columns) -> TimeTravelResult:
    """Compare `columns` of features_<checkpoint> for orders whose checkpoint_ts <= hide_after."""
    result = TimeTravelResult(hide_after, checkpoint)
    table = f"features_{checkpoint}"
    cols = ", ".join(columns)
    con = get_connection(full_db, read_only=True)
    try:
        attach_read_only(con, copy_db, "hidden")
        full = con.execute(
            f"SELECT {cols} FROM {table} WHERE checkpoint_ts <= {_lit(hide_after)} ORDER BY order_id"
        ).fetchall()
        hidden = con.execute(f"SELECT {cols} FROM hidden.{table} ORDER BY order_id").fetchall()
    finally:
        con.close()
    id_pos = columns.index("order_id")
    hidden_by_id = {row[id_pos]: row for row in hidden}
    for row in full:
        result.n_compared += 1
        other = hidden_by_id.get(row[id_pos])
        if other is None:
            bad = ["(row missing in the copy)"]
        else:
            bad = [c for c, a, b in zip(columns, row, other, strict=True) if not _same(a, b)]
        if bad:
            result.n_mismatches += 1
            if len(result.examples) < 10:
                result.examples.append((row[id_pos], bad))
    return result


def time_travel_run(
    build_fn, silver_db, full_db, hide_after, scratch, checkpoints, columns_by_checkpoint
) -> dict:
    """Hide the future after T, run `build_fn(silver_copy, features_copy)`, compare.

    Returns {checkpoint: TimeTravelResult}. The scratch copies are deleted by `scratch`.
    """
    tag = hide_after.strftime("%Y%m%d")
    copy_silver = scratch.path(f"tt_silver_{tag}")
    copy_features = scratch.path(f"tt_features_{tag}")
    for path in (copy_silver, copy_features):
        if path.is_file():
            path.unlink()
    make_hidden_copy(silver_db, copy_silver, hide_after)
    build_fn(copy_silver, copy_features)
    return {
        c: compare_features(full_db, copy_features, c, hide_after, columns_by_checkpoint[c])
        for c in checkpoints
    }
