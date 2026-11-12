"""Data contracts: header checks for the input files and Pandera checks for the silver tables.

A contract that fails raises an error and the pipeline STOPS before writing anything.
"""

import csv
import json
from pathlib import Path

import pandas as pd
import pandera.pandas as pa

from opsbrain.clean import settings

# Exact column names, in exact order, for each source file.
EXPECTED_HEADERS = {
    "erp_sellers.csv": ["seller_code", "seller_name", "city", "pincode", "seller_notes"],
    "erp_order_lines.csv": [
        "invoice_no",
        "order_ref",
        "line_no",
        "product_ref",
        "seller_code",
        "order_date",
        "last_updated",
        "status_text",
        "payment_mode",
        "customer_pincode",
        "unit_price_inr",
        "freight_inr",
    ],
    "warehouse_dispatch.csv": [
        "awb_no",
        "order_ref",
        "handover_date",
        "promised_date",
        "delivered_date",
        "courier_status",
        "last_updated",
    ],
}

# Files whose dates must be declared in the manifest.
FILES_WITH_DATES = ("erp_order_lines.csv", "warehouse_dispatch.csv")

STATUS_VALUES = [
    "delivered",
    "shipped",
    "canceled",
    "unavailable",
    "invoiced",
    "processing",
    "created",
    "approved",
]
PAYMENT_VALUES = ["COD", "PREPAID_UPI", "PREPAID_CARD", "PREPAID_NETBANKING"]
COURIER_VALUES = ["delivered", "in_transit"]


class SchemaDriftError(Exception):
    """An input file or the manifest does not look the way it was promised."""


class ContractError(Exception):
    """A cleaned table or a row count breaks a data contract."""


# ---------------------------------------------------------------- input files


def load_manifest(legacy_dir) -> dict:
    """Read source_manifest.json and check it has what the pipeline needs."""
    path = Path(legacy_dir) / "source_manifest.json"
    if not path.is_file():
        raise SchemaDriftError(f"Missing source manifest: {path}")
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise SchemaDriftError(f"Invalid source manifest {path}: {error}") from error
    files = manifest.get("files") if isinstance(manifest, dict) else None
    if not isinstance(files, dict):
        raise SchemaDriftError("Invalid source manifest: no 'files' section.")
    for name in EXPECTED_HEADERS:
        entry = files.get(name)
        if not isinstance(entry, dict):
            raise SchemaDriftError(f"Source manifest has no entry for {name}.")
        for key in ("delimiter", "encoding"):
            if not isinstance(entry.get(key), str) or not entry[key]:
                raise SchemaDriftError(f"Source manifest entry for {name} has no '{key}'.")
    for name in FILES_WITH_DATES:
        fmt = files[name].get("date_format")
        if fmt not in settings.SUPPORTED_DATE_FORMATS:
            raise SchemaDriftError(
                f"Unsupported declared date format for {name}: {fmt!r}. "
                f"Supported: {list(settings.SUPPORTED_DATE_FORMATS)}"
            )
    return manifest


def read_source_csv(path, manifest_entry: dict) -> list:
    """Read one CSV as text. Returns a list of dicts (every value trimmed).

    Each dict also has source_row_number: the 1-based position of the data row (header excluded).
    Raises SchemaDriftError if the file, the header or a row's field count is wrong.
    """
    path = Path(path)
    name = path.name
    if not path.is_file():
        raise SchemaDriftError(f"Missing file: {name}")
    expected = EXPECTED_HEADERS[name]
    rows = []
    with open(path, encoding=manifest_entry["encoding"], newline="") as handle:
        reader = csv.reader(handle, delimiter=manifest_entry["delimiter"])
        header = next(reader, None)
        if header is None:
            raise SchemaDriftError(f"{name}: the file is empty (no header).")
        header = [cell.strip() for cell in header]
        if header != expected:
            raise SchemaDriftError(
                f"{name}: header differs. Missing: {[c for c in expected if c not in header]}; "
                f"extra: {[c for c in header if c not in expected]}; "
                f"expected order {expected}, found {header}."
            )
        for number, cells in enumerate(reader, start=1):
            if len(cells) != len(expected):
                raise SchemaDriftError(
                    f"{name}: data row {number} has {len(cells)} fields, expected {len(expected)}."
                )
            row = {column: cell.strip() for column, cell in zip(expected, cells, strict=True)}
            row["source_row_number"] = number
            rows.append(row)
    return rows


# ------------------------------------------------------------- silver contracts

SILVER_ORDER_LINES_SCHEMA = pa.DataFrameSchema(
    {
        "line_key": pa.Column(nullable=False, unique=True),
        "order_ref": pa.Column(nullable=False),
        "line_no": pa.Column(nullable=False),
        "invoice_no": pa.Column(nullable=False),
        "product_ref": pa.Column(nullable=False),
        "seller_code": pa.Column(nullable=False),
        "seller_entity_id": pa.Column(nullable=False),
        "order_date": pa.Column(nullable=False),
        "last_updated": pa.Column(nullable=False),
        "status": pa.Column(nullable=False, checks=pa.Check.isin(STATUS_VALUES)),
        "payment_mode": pa.Column(nullable=False, checks=pa.Check.isin(PAYMENT_VALUES)),
        "unit_price_inr": pa.Column(nullable=False, checks=pa.Check(lambda s: s >= 0)),
        "freight_inr": pa.Column(nullable=False, checks=pa.Check(lambda s: s >= 0)),
    },
    # Other columns (customer_pincode, pincode_valid, source_row_number) are allowed.
    strict=False,
)

SILVER_DISPATCH_SCHEMA = pa.DataFrameSchema(
    {
        "order_ref": pa.Column(nullable=False, unique=True),
        "awb_no": pa.Column(nullable=False, unique=True),
        "handover_date": pa.Column(nullable=False),
        "promised_date": pa.Column(nullable=False),
        "last_updated": pa.Column(nullable=False),
        "courier_status": pa.Column(nullable=False, checks=pa.Check.isin(COURIER_VALUES)),
        "delivered_date": pa.Column(nullable=True),
    },
    checks=pa.Check(
        # When a delivered date is present it must not be earlier than the hand-over date.
        lambda df: df["delivered_date"].isna() | (df["delivered_date"] >= df["handover_date"]),
        name="delivered_not_before_handover",
    ),
    strict=False,
)

SILVER_SELLERS_SCHEMA = pa.DataFrameSchema(
    {"entity_id": pa.Column(nullable=False, unique=True)}, strict=False
)
SELLER_CODE_MAP_SCHEMA = pa.DataFrameSchema(
    {
        "seller_code": pa.Column(nullable=False, unique=True),
        "entity_id": pa.Column(nullable=False),
    },
    strict=False,
)


def _bad_rows_message(table: str, error: pa.errors.SchemaErrors) -> str:
    """Summarise a Pandera failure as: table, column, number of bad rows."""
    cases = error.failure_cases
    parts = []
    for column, group in cases.groupby("column", dropna=False):
        bad_rows = group["index"].nunique() if group["index"].notna().any() else len(group)
        parts.append(f"column {column}: {bad_rows} bad row(s) ({group['check'].iloc[0]})")
    return f"Contract violated in {table}: " + "; ".join(parts)


def validate_table(table: str, schema: pa.DataFrameSchema, frame: pd.DataFrame) -> None:
    """Check one table against its schema. Raises ContractError (nothing is written yet)."""
    try:
        schema.validate(frame, lazy=True)
    except pa.errors.SchemaErrors as error:
        raise ContractError(_bad_rows_message(table, error)) from error


def check_foreign_key(table: str, column: str, values: pd.Series, allowed: pd.Series) -> None:
    """Every value in `values` must exist in `allowed`."""
    bad = int((~values.isin(set(allowed))).sum())
    if bad:
        raise ContractError(
            f"Contract violated in {table}: column {column}: {bad} bad row(s) "
            f"(value not found in the parent table)"
        )


def validate_silver(order_lines, dispatch, sellers, code_map) -> None:
    """Run every silver contract. Raises ContractError on the first broken table."""
    validate_table("silver_sellers", SILVER_SELLERS_SCHEMA, sellers)
    validate_table("seller_code_map", SELLER_CODE_MAP_SCHEMA, code_map)
    check_foreign_key("seller_code_map", "entity_id", code_map["entity_id"], sellers["entity_id"])
    validate_table("silver_order_lines", SILVER_ORDER_LINES_SCHEMA, order_lines)
    check_foreign_key(
        "silver_order_lines",
        "seller_entity_id",
        order_lines["seller_entity_id"],
        sellers["entity_id"],
    )
    validate_table("silver_dispatch", SILVER_DISPATCH_SCHEMA, dispatch)


def check_row_accounting(
    source: str, read: int, silver: int, quarantine: int, dropped: int
) -> None:
    """Every row read must end in exactly one place: silver, quarantine or dropped duplicates."""
    if read != silver + quarantine + dropped:
        raise ContractError(
            f"Row accounting broken for {source}: read {read}, but silver {silver} + "
            f"quarantine {quarantine} + dropped duplicates {dropped} = {silver + quarantine + dropped}"
        )
