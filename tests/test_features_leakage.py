"""Leakage tests on the REAL data (these FAIL, not skip, if the data is missing).

(a) column whitelist, (b) time-travel test, (c) negative control: the harness must catch a
deliberately leaky feature builder.
"""

from datetime import datetime

import pytest
from support_fixtures import Scratch, item, make_silver, order
from support_timetravel import time_travel_run

from opsbrain import config
from opsbrain.legacy.settings import SYNTHETIC_COLUMNS
from opsbrain.model.features import build_features
from opsbrain.model.settings import (
    FEATURES_A,
    FEATURES_B,
    FORBIDDEN_SUBSTRINGS,
    META_COLUMNS,
    feature_columns,
)
from opsbrain.store.db import attach_read_only, get_connection

HIDE_AFTER_TIMES = [
    datetime(2017, 6, 1, 0, 0, 0),
    datetime(2017, 11, 1, 0, 0, 0),
    datetime(2018, 3, 1, 0, 0, 0),
]


def require_data():
    assert config.OLIST_SILVER_DB.is_file(), "silver is missing: run scripts/build_olist_silver.py"
    assert config.OLIST_FEATURES_DB.is_file(), "features are missing: run scripts/build_features.py"


# ---------------------------------------------------------------- (a) column whitelist


@pytest.mark.parametrize("checkpoint", ["A", "B"])
def test_feature_table_columns_equal_the_whitelist(checkpoint):
    require_data()
    con = get_connection(config.OLIST_FEATURES_DB, read_only=True)
    try:
        cols = [d[0] for d in con.execute(f"SELECT * FROM features_{checkpoint}").description]
    finally:
        con.close()
    assert cols == feature_columns(checkpoint)
    assert cols == META_COLUMNS + (FEATURES_A if checkpoint == "A" else FEATURES_B)


@pytest.mark.parametrize("names", [FEATURES_A, FEATURES_B], ids=["A", "B"])
def test_no_forbidden_text_in_any_feature_column_name(names):
    """STRICT substring match, no exceptions."""
    assert FORBIDDEN_SUBSTRINGS == [
        "status",
        "is_late",
        "days_late",
        "review",
        "delivered",
        "label",
    ]
    for name in names + META_COLUMNS:
        for text in FORBIDDEN_SUBSTRINGS:
            assert text not in name, f"{name} contains the forbidden text {text!r}"


def test_no_synthetic_column_in_features():
    assert not set(SYNTHETIC_COLUMNS) & set(FEATURES_A)
    assert not set(SYNTHETIC_COLUMNS) & set(FEATURES_B)
    assert not set(SYNTHETIC_COLUMNS) & set(META_COLUMNS)
    require_data()
    con = get_connection(config.OLIST_FEATURES_DB, read_only=True)
    try:
        for table in ("features_A", "features_B", "frame_A", "frame_B"):
            cols = {d[0] for d in con.execute(f"SELECT * FROM {table}").description}
            assert not cols & set(SYNTHETIC_COLUMNS), table
    finally:
        con.close()


# ---------------------------------------------------------------- (b) time-travel test


@pytest.fixture(scope="module")
def full_features():
    """Features built from the full silver data into a scratch file (deleted afterwards)."""
    require_data()
    s = Scratch("leak_full")
    path = s.path("features")
    if path.is_file():
        path.unlink()
    build_features(config.OLIST_SILVER_DB, path)
    yield path
    s.cleanup()


@pytest.mark.parametrize("hide_after", HIDE_AFTER_TIMES, ids=lambda t: t.strftime("%Y-%m-%d"))
def test_time_travel_real_data(full_features, scratch, hide_after):
    columns = {c: feature_columns(c) for c in ("A", "B")}
    results = time_travel_run(
        build_features, config.OLIST_SILVER_DB, full_features, hide_after, scratch,
        ("A", "B"), columns,
    )  # fmt: skip
    for checkpoint, result in results.items():
        print(
            f"time travel {hide_after:%Y-%m-%d} checkpoint {checkpoint}: "
            f"{result.n_compared} orders compared, {result.n_mismatches} mismatches"
        )
        assert result.n_compared > 100, "too few orders compared: the test would prove nothing"
        assert result.n_mismatches == 0, result.examples


# ---------------------------------------------------------------- (c) negative control


def tiny_world(path):
    """Seller S1 with an earlier order H1, order X, and a LATER order H2."""
    orders = [
        order("H1", "2017-05-01 10:00:00", "2017-05-20", carrier="2017-05-02 10:00:00",
              delivered="2017-05-30 10:00:00"),  # delivered before X: late (05-30 > 05-20)
        order("X", "2017-06-01 00:00:00", "2017-06-10", carrier="2017-06-02 00:00:00",
              delivered="2017-06-05 10:00:00"),
        order("H2", "2017-06-03 10:00:00", "2017-06-20", carrier="2017-06-04 10:00:00",
              delivered="2017-06-08 10:00:00"),  # delivered AFTER X's checkpoint, on time
    ]  # fmt: skip
    items = [item(o, 1, "P1", "S1", "10.00", "1.00") for o in ("H1", "X", "H2")]
    make_silver(path, orders=orders, order_items=items)


def leaky_own_delivery(silver_db, features_db):
    """A deliberately LEAKY builder: its feature is the order's OWN delivered timestamp."""
    con = get_connection(features_db)
    try:
        attach_read_only(con, silver_db, "silver")
        con.execute(
            "CREATE OR REPLACE TABLE features_A AS SELECT order_id, "
            "order_purchase_timestamp AS checkpoint_ts, "
            "CAST(order_delivered_customer_date AS VARCHAR) AS leak_own_delivered "
            "FROM silver.orders"
        )
    finally:
        con.close()


def leaky_seller_history_includes_later(silver_db, features_db):
    """A deliberately LEAKY builder: seller history that includes orders delivered LATER."""
    con = get_connection(features_db)
    try:
        attach_read_only(con, silver_db, "silver")
        con.execute(
            """
            CREATE OR REPLACE TABLE features_A AS
            SELECT o.order_id, o.order_purchase_timestamp AS checkpoint_ts,
                   (SELECT COUNT(*) FROM silver.order_label l
                    WHERE l.label_status = 'LABELED' AND l.order_id <> o.order_id) AS leak_n_prior
            FROM silver.orders o
            """
        )
    finally:
        con.close()


def honest_builder(silver_db, features_db):
    """The production builder, restricted to a tiny table for comparison."""
    build_features(silver_db, features_db)


def run_control(scratch, builder, columns, hide_after=datetime(2017, 6, 2, 0, 0, 0)):
    silver = scratch.path("silver")
    full = scratch.path("full")
    tiny_world(silver)
    if full.is_file():
        full.unlink()
    builder(silver, full)
    return time_travel_run(
        builder, silver, full, hide_after, scratch, ("A",), {"A": columns}
    )["A"]  # fmt: skip


def test_negative_control_catches_a_builder_that_uses_its_own_delivery_time(scratch):
    result = run_control(
        scratch, leaky_own_delivery, ["order_id", "checkpoint_ts", "leak_own_delivered"]
    )
    assert result.n_compared >= 2
    assert result.n_mismatches >= 1  # X is delivered on 06-05, after T = 06-02: the copy hides it
    assert any(oid == "X" for oid, _ in result.examples)


def test_negative_control_catches_a_seller_history_that_includes_later_orders(scratch):
    result = run_control(
        scratch, leaky_seller_history_includes_later, ["order_id", "checkpoint_ts", "leak_n_prior"]
    )
    assert result.n_compared >= 2
    assert result.n_mismatches >= 1  # H2 (delivered 06-08) is hidden in the copy, so counts differ


def test_negative_control_the_honest_builder_passes_on_the_same_world(scratch):
    result = run_control(scratch, honest_builder, feature_columns("A"))
    assert result.n_compared >= 2
    assert result.n_mismatches == 0, result.examples
