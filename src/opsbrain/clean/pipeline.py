"""The legacy cleaning pipeline: read, check, clean, validate contracts, then write everything.

Design principle: NO SILENT DROPS. Every input row ends up in exactly one place:
a silver table, a quarantine table, or the dropped-duplicates table.
Nothing is written until every check has passed, and then all tables go in ONE transaction.
"""

from collections import Counter
from pathlib import Path

import pandas as pd

from opsbrain import config
from opsbrain.clean import contracts
from opsbrain.clean.dispatch import RAW_COLUMNS as DISPATCH_RAW
from opsbrain.clean.dispatch import clean_dispatch
from opsbrain.clean.order_lines import RAW_COLUMNS as ORDER_LINE_RAW
from opsbrain.clean.order_lines import clean_order_lines
from opsbrain.clean.sellers import resolve_sellers
from opsbrain.store.db import get_connection

SELLERS_FILE = "erp_sellers.csv"
ORDER_LINES_FILE = "erp_order_lines.csv"
DISPATCH_FILE = "warehouse_dispatch.csv"

ORDER_LINE_COLUMNS = [
    "line_key",
    "order_ref",
    "line_no",
    "invoice_no",
    "product_ref",
    "seller_code",
    "seller_entity_id",
    "order_date",
    "last_updated",
    "status",
    "payment_mode",
    "customer_pincode",
    "pincode_valid",
    "unit_price_inr",
    "freight_inr",
    "source_row_number",
]
DISPATCH_COLUMNS = [
    "order_ref",
    "awb_no",
    "handover_date",
    "promised_date",
    "delivered_date",
    "courier_status",
    "last_updated",
    "source_row_number",
]
DROPPED_COLUMNS = ["source_row_number", "kept_source_row_number", "kind"]
QUARANTINE_COLUMNS_A = ["source_row_number", "reason", "detail"] + ORDER_LINE_RAW
QUARANTINE_COLUMNS_B = ["source_row_number", "reason", "detail"] + DISPATCH_RAW

# Table definitions: name -> (column, SQL type) list. Quarantine columns are text.
TABLES = {
    "silver_order_lines": [
        ("line_key", "VARCHAR"),
        ("order_ref", "VARCHAR"),
        ("line_no", "INTEGER"),
        ("invoice_no", "VARCHAR"),
        ("product_ref", "VARCHAR"),
        ("seller_code", "VARCHAR"),
        ("seller_entity_id", "VARCHAR"),
        ("order_date", "TIMESTAMP"),
        ("last_updated", "TIMESTAMP"),
        ("status", "VARCHAR"),
        ("payment_mode", "VARCHAR"),
        ("customer_pincode", "VARCHAR"),
        ("pincode_valid", "BOOLEAN"),
        ("unit_price_inr", "DECIMAL(12,2)"),
        ("freight_inr", "DECIMAL(12,2)"),
        ("source_row_number", "INTEGER"),
    ],
    "silver_dispatch": [
        ("order_ref", "VARCHAR"),
        ("awb_no", "VARCHAR"),
        ("handover_date", "DATE"),
        ("promised_date", "DATE"),
        ("delivered_date", "DATE"),
        ("courier_status", "VARCHAR"),
        ("last_updated", "DATE"),
        ("source_row_number", "INTEGER"),
    ],
    "silver_sellers": [
        ("entity_id", "VARCHAR"),
        ("canonical_name", "VARCHAR"),
        ("normalized_name", "VARCHAR"),
        ("city", "VARCHAR"),
        ("pincode", "VARCHAR"),
        ("member_count", "INTEGER"),
        ("seller_notes", "VARCHAR"),
    ],
    "seller_code_map": [("seller_code", "VARCHAR"), ("entity_id", "VARCHAR")],
    "seller_review_list": [
        ("code_a", "VARCHAR"),
        ("code_b", "VARCHAR"),
        ("normalized_name_a", "VARCHAR"),
        ("normalized_name_b", "VARCHAR"),
        ("similarity", "DOUBLE"),
        ("reason", "VARCHAR"),
        ("pincode_a", "VARCHAR"),
        ("pincode_b", "VARCHAR"),
        ("city_a", "VARCHAR"),
        ("city_b", "VARCHAR"),
    ],
    "quarantine_order_lines": [
        (c, "INTEGER" if c == "source_row_number" else "VARCHAR") for c in QUARANTINE_COLUMNS_A
    ],
    "quarantine_dispatch": [
        (c, "INTEGER" if c == "source_row_number" else "VARCHAR") for c in QUARANTINE_COLUMNS_B
    ],
    "dropped_duplicates_order_lines": [
        ("source_row_number", "INTEGER"),
        ("kept_source_row_number", "INTEGER"),
        ("kind", "VARCHAR"),
    ],
    "dropped_duplicates_dispatch": [
        ("source_row_number", "INTEGER"),
        ("kept_source_row_number", "INTEGER"),
        ("kind", "VARCHAR"),
    ],
    "run_summary": [("name", "VARCHAR"), ("value", "BIGINT")],
}


def check_output_path(silver_db_path) -> Path:
    """Refuse (before anything is created) any output path that is not a safe silver location.

    Allowed: inside the project, and (if under data/) only in data/silver or data/tmp.
    So data/raw, data/legacy and every other input folder under data/ are refused.
    """
    path = Path(silver_db_path).resolve()
    root = config.PROJECT_ROOT.resolve()
    data = root / "data"
    if root != path and root not in path.parents:
        raise ValueError(f"Refusing to write {path}: it is outside the project folder.")
    if data in path.parents:
        safe = (config.SILVER_DIR.resolve(), config.TMP_DIR.resolve())
        if not any(folder in path.parents for folder in safe):
            raise ValueError(f"Refusing to write {path}: not allowed inside this data folder.")
    return path


def _frame(rows: list, columns: list) -> pd.DataFrame:
    return pd.DataFrame(rows, columns=columns)


def _build_silver_frames(order_rows, dispatch_rows):
    """Turn cleaned rows into DataFrames with proper date columns (for contracts and writing)."""
    order_lines = _frame(order_rows, ORDER_LINE_COLUMNS)
    for column in ("order_date", "last_updated"):
        order_lines[column] = pd.to_datetime(order_lines[column])
    dispatch = _frame(dispatch_rows, DISPATCH_COLUMNS)
    for column in ("handover_date", "promised_date", "delivered_date", "last_updated"):
        dispatch[column] = pd.to_datetime(dispatch[column])
    return order_lines, dispatch


def _count_by(rows: list, *fields) -> Counter:
    return Counter(tuple(row[f] for f in fields) for row in rows)


def _summary_rows(prefix, read, silver, quarantine, dropped) -> list:
    """Counts only: rows read, silver, quarantine (by reason and detail), dropped by kind."""
    rows = [
        (f"{prefix}.rows_read", read),
        (f"{prefix}.silver_rows", len(silver)),
        (f"{prefix}.quarantine_rows", len(quarantine)),
        (f"{prefix}.dropped_rows", len(dropped)),
    ]
    for (reason, detail), count in sorted(_count_by(quarantine, "reason", "detail").items()):
        rows.append((f"{prefix}.quarantine.{reason}.{detail}", count))
    for (kind,), count in sorted(_count_by(dropped, "kind").items()):
        rows.append((f"{prefix}.dropped.{kind}", count))
    return rows


def _write_tables(silver_db_path: Path, tables: dict) -> None:
    """Write every table in ONE transaction (all or nothing)."""
    con = get_connection(silver_db_path)
    try:
        con.execute("BEGIN TRANSACTION")
        for name, columns in TABLES.items():
            ddl = ", ".join(f"{column} {sql_type}" for column, sql_type in columns)
            con.execute(f"CREATE OR REPLACE TABLE {name} ({ddl})")
            frame = tables[name].copy()
            for column, sql_type in columns:
                if sql_type.startswith("DECIMAL"):
                    # Decimals go in as exact text and are cast by DuckDB (no float rounding).
                    frame[column] = frame[column].astype(str)
            con.register("incoming", frame)
            casts = ", ".join(f"CAST({column} AS {sql_type})" for column, sql_type in columns)
            con.execute(f"INSERT INTO {name} SELECT {casts} FROM incoming")
            con.unregister("incoming")
        con.execute("COMMIT")
    except Exception:
        con.execute("ROLLBACK")
        raise
    finally:
        con.close()


def run_legacy_pipeline(legacy_dir, silver_db_path) -> dict:
    """Run the whole cleaning pipeline. Returns {table name: row count}."""
    silver_db_path = check_output_path(silver_db_path)
    legacy_dir = Path(legacy_dir)

    # 1. Read and header-check all inputs (any drift stops here, before anything is written).
    manifest = contracts.load_manifest(legacy_dir)
    files = manifest["files"]
    raw = {
        name: contracts.read_source_csv(legacy_dir / name, files[name])
        for name in (SELLERS_FILE, ORDER_LINES_FILE, DISPATCH_FILE)
    }

    # 2. Resolve sellers, then clean both sources.
    sellers_frame = pd.DataFrame(raw[SELLERS_FILE]).drop(columns=["source_row_number"])
    sellers = resolve_sellers(sellers_frame)
    code_map = dict(
        zip(sellers.code_map["seller_code"], sellers.code_map["entity_id"], strict=True)
    )
    a_silver, a_quarantine, a_dropped = clean_order_lines(
        raw[ORDER_LINES_FILE], code_map, files[ORDER_LINES_FILE]["date_format"]
    )
    b_silver, b_quarantine, b_dropped = clean_dispatch(
        raw[DISPATCH_FILE], files[DISPATCH_FILE]["date_format"]
    )

    # 3. Contracts and row accounting (still nothing written).
    order_lines, dispatch = _build_silver_frames(a_silver, b_silver)
    contracts.validate_silver(order_lines, dispatch, sellers.entities, sellers.code_map)
    a_read, b_read = len(raw[ORDER_LINES_FILE]), len(raw[DISPATCH_FILE])
    contracts.check_row_accounting(
        "order lines", a_read, len(a_silver), len(a_quarantine), len(a_dropped)
    )
    contracts.check_row_accounting(
        "dispatch", b_read, len(b_silver), len(b_quarantine), len(b_dropped)
    )

    # 4. Build the summary counts and write everything at once.
    summary = _summary_rows("order_lines", a_read, a_silver, a_quarantine, a_dropped)
    summary += _summary_rows("dispatch", b_read, b_silver, b_quarantine, b_dropped)
    summary += [("sellers.rows", len(sellers_frame))]
    summary += [("sellers.entities", len(sellers.entities))]
    summary += [("sellers.auto_merge_pairs", sellers.merge_pairs)]
    summary += [("sellers.review_pairs", len(sellers.review))]
    for reason, count in sorted(Counter(sellers.review["reason"]).items()):
        summary.append((f"sellers.review.{reason}", count))

    tables = {
        "silver_order_lines": order_lines,
        "silver_dispatch": dispatch,
        "silver_sellers": sellers.entities,
        "seller_code_map": sellers.code_map,
        "seller_review_list": sellers.review,
        "quarantine_order_lines": _frame(a_quarantine, QUARANTINE_COLUMNS_A),
        "quarantine_dispatch": _frame(b_quarantine, QUARANTINE_COLUMNS_B),
        "dropped_duplicates_order_lines": _frame(a_dropped, DROPPED_COLUMNS),
        "dropped_duplicates_dispatch": _frame(b_dropped, DROPPED_COLUMNS),
        "run_summary": _frame(summary, ["name", "value"]),
    }
    _write_tables(silver_db_path, tables)
    return {name: len(frame) for name, frame in tables.items()}
