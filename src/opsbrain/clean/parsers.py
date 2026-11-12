"""Small, strict parsers. They never repair or guess: a value is valid or it is not."""

import re
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal

from opsbrain.clean import settings

# The "shape" of each declared date format, written with plain digits only.
DATE_SHAPES = {
    settings.FORMAT_DATE_TIME: re.compile(r"[0-9]{2}-[0-9]{2}-[0-9]{4} [0-9]{2}:[0-9]{2}"),
    settings.FORMAT_DATE_ONLY: re.compile(r"[0-9]{2}/[0-9]{2}/[0-9]{4}"),
}

# Amount: optional "₹" or "Rs." (and one optional space), then digits with
# no grouping, western grouping (1,234,567) or Indian grouping (12,34,567),
# then optionally "." and one or two digits. No minus sign.
_INTEGER_PART = r"(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+|[0-9]{1,2}(?:,[0-9]{2})*,[0-9]{3})"
AMOUNT_PATTERN = re.compile(r"(?:(?:₹|Rs\.) ?)?" + _INTEGER_PART + r"(?:\.[0-9]{1,2})?")

PINCODE_PATTERN = re.compile(r"[1-9][0-9]{5}")


def parse_declared_date(text: str, fmt: str):
    """Read a date using ONLY the declared format.

    Returns (value, error). error is None, "DATE_FORMAT_MISMATCH" (wrong shape)
    or "DATE_IMPOSSIBLE" (right shape, but not a real calendar date or time).
    """
    shape = DATE_SHAPES.get(fmt)
    if shape is None:
        raise ValueError(f"Unsupported date format: {fmt!r}")
    if not shape.fullmatch(text):
        return None, "DATE_FORMAT_MISMATCH"
    try:
        return datetime.strptime(text, fmt), None
    except ValueError:
        return None, "DATE_IMPOSSIBLE"


def parse_amount_inr(text: str):
    """Read a rupee amount. Returns (Decimal with 2 places, None) or (None, "AMOUNT_UNPARSEABLE")."""
    if not AMOUNT_PATTERN.fullmatch(text):
        return None, "AMOUNT_UNPARSEABLE"
    number = text
    for prefix in ("₹", "Rs."):
        if number.startswith(prefix):
            number = number[len(prefix) :].lstrip(" ")
    number = number.replace(",", "")
    return Decimal(number).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP), None


def normalize_pincode(text: str):
    """Return (pincode or None, pincode_valid). A bad pincode becomes NULL, never repaired."""
    cleaned = text.strip(" ")
    if PINCODE_PATTERN.fullmatch(cleaned):
        return cleaned, True
    return None, False


def normalize_text(text: str) -> str:
    """Casefold, trim and collapse repeated spaces (used before looking up a code list)."""
    return " ".join(text.casefold().split())
