"""Clean the warehouse dispatch export (Source B): row checks, then duplicate handling."""

from opsbrain.clean import mappings
from opsbrain.clean.order_lines import dedupe_rows, finish, quarantine_row
from opsbrain.clean.parsers import normalize_text, parse_declared_date

RAW_COLUMNS = [
    "awb_no",
    "order_ref",
    "handover_date",
    "promised_date",
    "delivered_date",
    "courier_status",
    "last_updated",
]


def check_dispatch_row(row: dict, fmt: str):
    """Return (clean candidate, None) or (None, (reason, detail)). First failure wins."""
    if not row["order_ref"]:
        return None, ("ORDER_REF_BLANK", "order_ref")
    for column in ("awb_no", "handover_date", "promised_date", "last_updated"):
        if not row[column]:
            return None, ("REQUIRED_VALUE_MISSING", column)

    dates = {}
    for column in ("handover_date", "promised_date", "delivered_date", "last_updated"):
        if column == "delivered_date" and not row[column]:
            dates[column] = None  # blank means "not delivered yet"
            continue
        value, error = parse_declared_date(row[column], fmt)
        if error:
            return None, (error, column)
        dates[column] = value.date()

    status = mappings.COURIER_LOOKUP.get(normalize_text(row["courier_status"]))
    if status is None:
        return None, ("COURIER_STATUS_UNMAPPED", "courier_status")

    delivered = dates["delivered_date"]
    if delivered is not None and delivered < dates["handover_date"]:
        return None, ("DELIVERED_BEFORE_HANDOVER", "delivered_date")

    candidate = {
        "order_ref": row["order_ref"],
        "awb_no": row["awb_no"],
        "handover_date": dates["handover_date"],
        "promised_date": dates["promised_date"],
        "delivered_date": delivered,
        "courier_status": status,
        "last_updated": dates["last_updated"],
        "source_row_number": row["source_row_number"],
        "raw": row,
    }
    return candidate, None


def clean_dispatch(rows: list, fmt: str):
    """Returns (silver rows, quarantine rows, dropped-duplicate rows), each sorted by source row."""
    candidates, quarantine = [], []
    for row in rows:
        candidate, failure = check_dispatch_row(row, fmt)
        if failure:
            quarantine.append(quarantine_row(row, RAW_COLUMNS, failure[0], failure[1]))
        else:
            candidates.append(candidate)

    kept, conflicts, dropped = dedupe_rows(candidates, "order_ref", RAW_COLUMNS)
    quarantine.extend(conflicts)
    return finish(kept, quarantine, dropped)
