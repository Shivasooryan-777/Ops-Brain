"""Clean the order-line export (Source A): row checks, then duplicate handling."""

from opsbrain.clean import mappings
from opsbrain.clean.parsers import (
    normalize_pincode,
    normalize_text,
    parse_amount_inr,
    parse_declared_date,
)

RAW_COLUMNS = [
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
]


def quarantine_row(row: dict, columns: list, reason: str, detail: str) -> dict:
    """A quarantine record: source_row_number, reason, detail, plus every raw column as text."""
    record = {"source_row_number": row["source_row_number"], "reason": reason, "detail": detail}
    for column in columns:
        record[column] = row[column]
    return record


def _business(row: dict) -> dict:
    """The cleaned business columns of a candidate (no row number, no raw copy)."""
    return {k: v for k, v in row.items() if k not in ("source_row_number", "raw")}


def _dropped(row: dict, keeper: dict, kind: str) -> dict:
    return {
        "source_row_number": row["source_row_number"],
        "kept_source_row_number": keeper["source_row_number"],
        "kind": kind,
    }


def dedupe_rows(candidates: list, key_field: str, columns: list):
    """Apply the duplicate rules to clean candidates (shared by both sources).

    Returns (kept rows, quarantine records, dropped-duplicate records).
    - Latest last_updated wins; older rows are SUPERSEDED_BY_LATER_UPDATE.
    - A tie on the latest last_updated: identical rows -> keep the lowest source_row_number,
      the rest are EXACT_DUPLICATE; different rows -> every row of that key is quarantined.
    """
    groups = {}
    for candidate in candidates:
        groups.setdefault(candidate[key_field], []).append(candidate)

    kept, quarantined, dropped = [], [], []
    for group in groups.values():
        if len(group) == 1:
            kept.append(group[0])
            continue
        latest = max(row["last_updated"] for row in group)
        winners = [row for row in group if row["last_updated"] == latest]
        older = [row for row in group if row["last_updated"] != latest]
        first = _business(winners[0])
        if any(_business(row) != first for row in winners[1:]):
            for row in group:
                record = quarantine_row(row["raw"], columns, "CONFLICTING_DUPLICATES", key_field)
                quarantined.append(record)
            continue
        winners.sort(key=lambda row: row["source_row_number"])
        keeper = winners[0]
        kept.append(keeper)
        for row in winners[1:]:
            dropped.append(_dropped(row, keeper, "EXACT_DUPLICATE"))
        for row in older:
            dropped.append(_dropped(row, keeper, "SUPERSEDED_BY_LATER_UPDATE"))
    return kept, quarantined, dropped


def check_order_line(row: dict, code_map: dict, fmt: str):
    """Return (clean candidate, None) or (None, (reason, detail)). First failure wins."""
    if not row["order_ref"]:
        return None, ("ORDER_REF_BLANK", "order_ref")
    for column in ("invoice_no", "product_ref", "seller_code", "order_date", "last_updated"):
        if not row[column]:
            return None, ("REQUIRED_VALUE_MISSING", column)
    line_no = row["line_no"]
    if not (line_no.isascii() and line_no.isdigit() and int(line_no) > 0):
        return None, ("LINE_NO_INVALID", "line_no")

    dates = {}
    for column in ("order_date", "last_updated"):
        dates[column], error = parse_declared_date(row[column], fmt)
        if error:
            return None, (error, column)

    status = mappings.STATUS_LOOKUP.get(normalize_text(row["status_text"]))
    if status is None:
        return None, ("STATUS_UNMAPPED", "status_text")
    payment = mappings.PAYMENT_LOOKUP.get(normalize_text(row["payment_mode"]))
    if payment is None:
        return None, ("PAYMENT_UNMAPPED", "payment_mode")

    amounts = {}
    for column in ("unit_price_inr", "freight_inr"):
        amounts[column], error = parse_amount_inr(row[column])
        if error:
            return None, (error, column)

    if row["seller_code"] not in code_map:
        return None, ("SELLER_CODE_UNKNOWN", "seller_code")

    pincode, pincode_valid = normalize_pincode(row["customer_pincode"])
    number = int(line_no)
    candidate = {
        "line_key": f"{row['order_ref']}|{number}",
        "order_ref": row["order_ref"],
        "line_no": number,
        "invoice_no": row["invoice_no"],
        "product_ref": row["product_ref"],
        "seller_code": row["seller_code"],
        "seller_entity_id": code_map[row["seller_code"]],
        "order_date": dates["order_date"],
        "last_updated": dates["last_updated"],
        "status": status,
        "payment_mode": payment,
        "customer_pincode": pincode,
        "pincode_valid": pincode_valid,
        "unit_price_inr": amounts["unit_price_inr"],
        "freight_inr": amounts["freight_inr"],
        "source_row_number": row["source_row_number"],
        "raw": row,
    }
    return candidate, None


def finish(kept: list, quarantine: list, dropped: list):
    """Remove the raw copy from kept rows and sort everything by source row number."""
    silver = [{k: v for k, v in row.items() if k != "raw"} for row in kept]
    silver.sort(key=lambda r: r["source_row_number"])
    quarantine.sort(key=lambda r: r["source_row_number"])
    dropped.sort(key=lambda r: r["source_row_number"])
    return silver, quarantine, dropped


def clean_order_lines(rows: list, code_map: dict, fmt: str):
    """Returns (silver rows, quarantine rows, dropped-duplicate rows), each sorted by source row."""
    candidates, quarantine = [], []
    for row in rows:
        candidate, failure = check_order_line(row, code_map, fmt)
        if failure:
            quarantine.append(quarantine_row(row, RAW_COLUMNS, failure[0], failure[1]))
        else:
            candidates.append(candidate)

    kept, conflicts, dropped = dedupe_rows(candidates, "line_key", RAW_COLUMNS)
    quarantine.extend(conflicts)
    return finish(kept, quarantine, dropped)
