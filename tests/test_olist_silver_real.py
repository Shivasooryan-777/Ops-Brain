"""Checks on the REAL Olist silver database. These FAIL (not skip) if the data is missing."""

import pytest

from opsbrain import config
from opsbrain.legacy.settings import SYNTHETIC_COLUMNS
from opsbrain.olist import regions
from opsbrain.olist.tables import SPECS
from opsbrain.store.db import attach_read_only, get_connection


@pytest.fixture(scope="module")
def con():
    assert config.BRONZE_DB.is_file(), "bronze database is missing: run scripts/load_bronze.py"
    assert config.OLIST_SILVER_DB.is_file(), (
        "Olist silver database is missing: run scripts/build_olist_silver.py"
    )
    c = get_connection(config.OLIST_SILVER_DB, read_only=True)
    attach_read_only(c, config.BRONZE_DB, "bronze")
    yield c
    c.close()


def count(con, sql):
    return con.execute(sql).fetchone()[0]


@pytest.mark.parametrize("spec", SPECS, ids=lambda s: s.name)
def test_accounting_identity_against_bronze(con, spec):
    bronze = count(con, f'SELECT COUNT(*) FROM bronze."{spec.bronze}"')
    silver = count(con, f'SELECT COUNT(*) FROM main."{spec.name}"')
    quarantined = count(con, f'SELECT COUNT(*) FROM main."quarantine_{spec.name}"')
    assert bronze == silver + quarantined
    stored = con.execute(
        "SELECT bronze_rows, silver_rows, quarantine_rows FROM _row_accounting "
        "WHERE table_name = ?",
        [spec.name],
    ).fetchone()
    assert stored == (bronze, silver, quarantined)


@pytest.mark.parametrize("spec", [s for s in SPECS if s.key], ids=lambda s: s.name)
def test_keys_are_unique(con, spec):
    key = ", ".join(f'"{k}"' for k in spec.key)
    rows = count(con, f'SELECT COUNT(*) FROM main."{spec.name}"')
    distinct = count(con, f'SELECT COUNT(*) FROM (SELECT DISTINCT {key} FROM main."{spec.name}")')
    assert rows == distinct


def test_order_label_has_one_row_per_order_and_counts_add_up(con):
    orders = count(con, "SELECT COUNT(*) FROM orders")
    labels = count(con, "SELECT COUNT(*) FROM order_label")
    assert labels == orders
    assert count(con, "SELECT COUNT(DISTINCT order_id) FROM order_label") == orders
    labeled = count(con, "SELECT COUNT(*) FROM order_label WHERE label_status = 'LABELED'")
    excluded = count(con, "SELECT COUNT(*) FROM order_label WHERE label_status = 'EXCLUDED'")
    assert labeled + excluded == orders
    late = count(con, "SELECT COUNT(*) FROM order_label WHERE is_late")
    on_time = count(con, "SELECT COUNT(*) FROM order_label WHERE NOT is_late")
    assert late + on_time == labeled
    with_reason = count(con, "SELECT COUNT(*) FROM order_label WHERE exclusion_reason IS NOT NULL")
    assert with_reason == excluded


def test_sequence_quarantine_matches_the_label_reason(con):
    in_label = count(
        con, "SELECT COUNT(*) FROM order_label WHERE exclusion_reason = 'IMPOSSIBLE_SEQUENCE'"
    )
    assert count(con, "SELECT COUNT(*) FROM quarantine_order_sequence") == in_label


def test_every_state_maps_to_a_region(con):
    states = set(regions.STATES)
    for table, column in (("customers", "customer_state"), ("sellers", "seller_state")):
        rows = con.execute(f'SELECT DISTINCT {column} FROM main."{table}"').fetchall()
        found = {r[0] for r in rows}
        assert found <= states, f"{table} has a state outside the region map"
    assert count(con, "SELECT COUNT(*) FROM customers WHERE customer_region IS NULL") == 0


def test_no_synthetic_legacy_column_in_any_olist_silver_table(con):
    tables = [s.name for s in SPECS] + ["order_label"]
    for table in tables:
        columns = {
            r[0]
            for r in con.execute(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_name = ? AND table_catalog = current_database()",
                [table],
            ).fetchall()
        }
        assert columns, f"table {table} not found"
        assert not columns & set(SYNTHETIC_COLUMNS), f"{table} has a synthetic column"
