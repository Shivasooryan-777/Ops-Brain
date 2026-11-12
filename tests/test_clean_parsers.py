"""Table-driven tests for the strict parsers and the code lists."""

from datetime import datetime
from decimal import Decimal

import pytest

from opsbrain.clean import mappings, settings
from opsbrain.clean.parsers import (
    normalize_pincode,
    normalize_text,
    parse_amount_inr,
    parse_declared_date,
)

A = settings.FORMAT_DATE_TIME
B = settings.FORMAT_DATE_ONLY


@pytest.mark.parametrize(
    "text, fmt, expected",
    [
        ("03-04-2018 14:05", A, datetime(2018, 4, 3, 14, 5)),
        ("29-02-2016 00:00", A, datetime(2016, 2, 29, 0, 0)),
        ("03/04/2018", B, datetime(2018, 4, 3)),
        ("31/12/2017", B, datetime(2017, 12, 31)),
    ],
)
def test_valid_dates(text, fmt, expected):
    assert parse_declared_date(text, fmt) == (expected, None)


@pytest.mark.parametrize(
    "text, fmt",
    [
        ("31-02-2018 10:00", A),  # no 31 February
        ("10-13-2018 10:00", A),  # month 13
        ("00-05-2018 10:00", A),  # day 00
        ("29-02-2017 10:00", A),  # 2017 is not a leap year
        ("10-05-2018 25:00", A),  # hour 25
        ("31/04/2018", B),  # no 31 April
        ("29/02/2017", B),
    ],
)
def test_impossible_dates(text, fmt):
    assert parse_declared_date(text, fmt) == (None, "DATE_IMPOSSIBLE")


@pytest.mark.parametrize(
    "text, fmt",
    [
        ("03.04.2018", A),
        ("2018-04-03", A),
        ("04/03/2018 14:05", A),
        ("3-4-2018 1:05", A),
        ("03-04-2018", B),
        ("", A),
        ("03/04/2018 ", B),
    ],
)
def test_wrong_shapes(text, fmt):
    assert parse_declared_date(text, fmt) == (None, "DATE_FORMAT_MISMATCH")


def test_unsupported_format_is_refused():
    with pytest.raises(ValueError):
        parse_declared_date("2018-04-03", "%Y-%m-%d")


@pytest.mark.parametrize(
    "text, expected",
    [
        ("318.00", Decimal("318.00")),  # plain
        ("998.0", Decimal("998.00")),  # one decimal
        ("1234", Decimal("1234.00")),
        ("₹1,234.50", Decimal("1234.50")),  # rupee sign, western grouping
        ("₹ 1,234,567.05", Decimal("1234567.05")),
        ("Rs. 12,34,567.00", Decimal("1234567.00")),  # Rs. with Indian grouping
        ("Rs.2,398.00", Decimal("2398.00")),
    ],
)
def test_amounts(text, expected):
    value, error = parse_amount_inr(text)
    assert error is None
    assert value == expected
    assert value.as_tuple().exponent == -2


@pytest.mark.parametrize(
    "text", ["TBD", "N/A", "--", "", "1.234,50", "-5", "Rs 5", "12,3456", "1.234"]
)
def test_junk_amounts(text):
    assert parse_amount_inr(text) == (None, "AMOUNT_UNPARSEABLE")


@pytest.mark.parametrize(
    "text, expected",
    [
        ("560001", ("560001", True)),
        (" 110372 ", ("110372", True)),
        ("56001", (None, False)),
        ("560 001", (None, False)),
        ("56OO01", (None, False)),
        ("NA", (None, False)),
        ("", (None, False)),
        ("060001", (None, False)),
    ],
)
def test_pincodes(text, expected):
    assert normalize_pincode(text) == expected


def test_normalize_text():
    assert normalize_text("  In   TRANSIT ") == "in transit"


@pytest.mark.parametrize(
    "table, lookup",
    [
        (mappings.ORDER_STATUS, mappings.STATUS_LOOKUP),
        (mappings.PAYMENT_MODE, mappings.PAYMENT_LOOKUP),
        (mappings.COURIER_STATUS, mappings.COURIER_LOOKUP),
    ],
)
def test_every_mapping_value(table, lookup):
    for canonical, spellings in table.items():
        for spelling in spellings:
            # Exact, upper-case and messy-spacing versions all map to the canonical value.
            for variant in (spelling, spelling.upper(), f"  {spelling.replace(' ', '   ')} "):
                assert lookup.get(normalize_text(variant)) == canonical


@pytest.mark.parametrize(
    "lookup", [mappings.STATUS_LOOKUP, mappings.PAYMENT_LOOKUP, mappings.COURIER_LOOKUP]
)
@pytest.mark.parametrize("text", ["", "(blank)", "??", "TEST", "unknown"])
def test_unmapped_values(lookup, text):
    assert lookup.get(normalize_text(text)) is None
