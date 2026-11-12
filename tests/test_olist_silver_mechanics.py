"""Mechanics of the Olist silver build, using tiny bronze fixtures inside the project."""

import pytest

from opsbrain.olist.silver import (
    AccountingError,
    OrphanError,
    build_olist_silver,
    check_accounting,
)
from opsbrain.olist.tables import REASON_CODES, SPECS
from opsbrain.store.db import get_connection

T = "2017-01-01 10:00:00"

GOOD = {
    "product_category_name_translation": [("cat1", "cat_en")],
    "olist_customers_dataset": [("c1", "u1", "01000", "sao paulo", "SP")],
    "olist_sellers_dataset": [("s1", "01000", "sao paulo", "SP")],
    "olist_products_dataset": [("p1", "cat1", "10", "20", "1", "100", "10", "10", "10")],
    "olist_orders_dataset": [
        (
            "o1",
            "c1",
            "delivered",
            T,
            T,
            "2017-01-02 10:00:00",
            "2017-01-05 10:00:00",
            "2017-01-10 00:00:00",
        )
    ],
    "olist_order_items_dataset": [("o1", "1", "p1", "s1", T, "10.00", "2.00")],
    "olist_order_payments_dataset": [("o1", "1", "credit_card", "1", "12.00")],
    "olist_order_reviews_dataset": [("r1", "o1", "5", None, None, T, T)],
    "olist_geolocation_dataset": [("01000", "-23.5", "-46.6", "sao paulo", "SP")],
}


def order(order_id, status="delivered", purchase=T):
    return (order_id, "c1", status, purchase, None, None, None, None)


# One bad row (or group) per reason code. table -> (extra rows)
BAD = {
    "olist_customers_dataset": [
        ("c_miss", "u", "01000", "   ", "SP"),  # whitespace-only = MISSING_REQUIRED
        ("c_state", "u", "01000", "x", "XX"),  # UNKNOWN_STATE
        ("c_zip", "u", "1234", "x", "SP"),  # BAD_ZIP
    ],
    "olist_orders_dataset": [
        order("o_status", "weird"),  # UNKNOWN_STATUS
        order("o_ts", purchase="2017-13-45 99:99:99"),  # BAD_TIMESTAMP
        GOOD["olist_orders_dataset"][0],  # EXACT_DUPLICATE_ROW (copy of o1)
        order("o_kc", "shipped"),  # KEY_CONFLICT (two different rows, same key)
        order("o_kc", "created"),
    ],
    "olist_order_items_dataset": [
        ("o1", "2", "p1", "s1", T, "abc", "2.00"),  # BAD_NUMBER
        ("o1", "3", "p1", "s1", T, "-5.00", "2.00"),  # NEGATIVE_VALUE
    ],
    "olist_order_reviews_dataset": [("r2", "o1", "9", None, None, T, T)],  # SCORE_OUT_OF_RANGE
    "olist_geolocation_dataset": [
        ("01000", "50.0", "-46.6", "x", "SP"),  # OUT_OF_BRAZIL_BOUNDS
        GOOD["olist_geolocation_dataset"][0],  # exact copy: geolocation is NOT deduplicated
    ],
}


def write_bronze(path, extra=None):
    """Create a tiny all-text bronze database from GOOD rows plus `extra` rows per table."""
    extra = extra or {}
    con = get_connection(path)
    try:
        for spec in SPECS:
            cols = ", ".join(f'"{c.source}" VARCHAR' for c in spec.cols)
            con.execute(f'CREATE TABLE "{spec.bronze}" ({cols})')
            rows = GOOD[spec.bronze] + extra.get(spec.bronze, [])
            marks = ", ".join("?" for _ in spec.cols)
            con.executemany(f'INSERT INTO "{spec.bronze}" VALUES ({marks})', rows)
    finally:
        con.close()
    return path


def run(tmp_path, extra=None):
    bronze = write_bronze(tmp_path / "bronze.duckdb", extra)
    silver, report = tmp_path / "silver.duckdb", tmp_path / "summary.md"
    return build_olist_silver(bronze, silver, report), silver, report


def quarantine(silver, table):
    con = get_connection(silver, read_only=True)
    try:
        return con.execute(
            f'SELECT reason_code, reason_detail FROM "quarantine_{table}" ORDER BY bronze_rowid'
        ).fetchall()
    finally:
        con.close()


def test_clean_fixture_has_no_quarantine(tmp_path):
    result, _, _ = run(tmp_path)
    assert all(r["quarantine_rows"] == 0 for r in result["accounting"])


def test_every_reason_code_is_produced(tmp_path):
    result, _, _ = run(tmp_path, BAD)
    seen = set()
    for row in result["accounting"]:
        seen |= {code for code, n in row["reasons"].items() if n > 0}
    assert seen == set(REASON_CODES)


def test_reasons_land_on_the_right_rows(tmp_path):
    _, silver, _ = run(tmp_path, BAD)
    assert quarantine(silver, "customers") == [
        ("MISSING_REQUIRED", "customer_city"),
        ("UNKNOWN_STATE", "customer_state"),
        ("BAD_ZIP", "customer_zip_code_prefix"),
    ]
    assert [r[0] for r in quarantine(silver, "orders")] == [
        "UNKNOWN_STATUS",
        "BAD_TIMESTAMP",
        "EXACT_DUPLICATE_ROW",
        "KEY_CONFLICT",
        "KEY_CONFLICT",
    ]
    assert [r[0] for r in quarantine(silver, "order_items")] == ["BAD_NUMBER", "NEGATIVE_VALUE"]
    assert [r[0] for r in quarantine(silver, "order_reviews")] == ["SCORE_OUT_OF_RANGE"]
    assert [r[0] for r in quarantine(silver, "geolocation")] == ["OUT_OF_BRAZIL_BOUNDS"]


def test_key_conflict_keeps_neither_copy_and_duplicate_keeps_the_first(tmp_path):
    _, silver, _ = run(tmp_path, BAD)
    con = get_connection(silver, read_only=True)
    try:
        ids = [r[0] for r in con.execute("SELECT order_id FROM orders").fetchall()]
    finally:
        con.close()
    assert ids == ["o1"]  # the first o1 stays, the copy goes; o_kc has no copy in silver


def test_geolocation_is_not_deduplicated(tmp_path):
    _, silver, _ = run(tmp_path, BAD)
    con = get_connection(silver, read_only=True)
    try:
        assert con.execute("SELECT COUNT(*) FROM geolocation").fetchone()[0] == 2
    finally:
        con.close()


def test_accounting_identity_holds_and_is_stored(tmp_path):
    result, silver, _ = run(tmp_path, BAD)
    for r in result["accounting"]:
        assert r["bronze_rows"] == r["silver_rows"] + r["quarantine_rows"]
    con = get_connection(silver, read_only=True)
    try:
        rows = con.execute(
            "SELECT bronze_rows - silver_rows - quarantine_rows FROM _row_accounting"
        ).fetchall()
    finally:
        con.close()
    assert len(rows) == 9 and all(r[0] == 0 for r in rows)


def test_broken_accounting_raises():
    broken = [
        {"table": "t", "bronze_rows": 10, "silver_rows": 7, "quarantine_rows": 2, "reasons": {}}
    ]
    with pytest.raises(AccountingError):
        check_accounting(broken)
    reasons_off = [
        {
            "table": "t",
            "bronze_rows": 10,
            "silver_rows": 7,
            "quarantine_rows": 3,
            "reasons": {"BAD_ZIP": 1},
        }
    ]
    with pytest.raises(AccountingError):
        check_accounting(reasons_off)


def test_orphan_fails_loudly_after_the_report_is_written(tmp_path):
    orphan = {"olist_order_items_dataset": [("o1", "2", "p_missing", "s1", T, "1.00", "1.00")]}
    bronze = write_bronze(tmp_path / "bronze.duckdb", orphan)
    report = tmp_path / "summary.md"
    with pytest.raises(OrphanError, match="order_items -> products"):
        build_olist_silver(bronze, tmp_path / "silver.duckdb", report)
    text = report.read_text(encoding="utf-8")
    assert "order_items -> products" in text
    assert "Failed checks: order_items -> products" in text
