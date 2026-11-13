"""Brute-force check of the as-of history features on REAL data (FAILS, not skips, if missing).

For a fixed-seed random sample of 300 orders per checkpoint, the five history features are
recomputed with plain Python loops over order_label and silver orders, and must agree EXACTLY
with the feature tables.
"""

import random
from datetime import timedelta

import pytest

from opsbrain import config
from opsbrain.store.db import attach_read_only, get_connection

SEED = 20261113
SAMPLE_SIZE = 300


@pytest.fixture(scope="module")
def world():
    assert config.OLIST_SILVER_DB.is_file(), "silver is missing: run scripts/build_olist_silver.py"
    assert config.OLIST_FEATURES_DB.is_file(), "features are missing: run scripts/build_features.py"
    con = get_connection(config.OLIST_FEATURES_DB, read_only=True)
    attach_read_only(con, config.OLIST_SILVER_DB, "silver")
    try:
        # history: LABELED orders with delivered timestamp, is_late, days_late
        history = con.execute(
            "SELECT o.order_id, o.order_delivered_customer_date, l.is_late, l.days_late "
            "FROM silver.order_label l JOIN silver.orders o USING (order_id) "
            "WHERE l.label_status = 'LABELED'"
        ).fetchall()
        sellers_of = {}
        for order_id, seller_id in con.execute(
            "SELECT DISTINCT order_id, seller_id FROM silver.order_items"
        ).fetchall():
            sellers_of.setdefault(order_id, set()).add(seller_id)
        tables = {}
        for checkpoint in ("A", "B"):
            tables[checkpoint] = con.execute(
                f"SELECT order_id, checkpoint_ts, primary_seller_id, seller_n_prior, "
                f"seller_prior_late_rate, seller_prior_mean_delay_days, network_recent_n_30d, "
                f"network_recent_late_rate_30d FROM features_{checkpoint} ORDER BY order_id"
            ).fetchall()
    finally:
        con.close()
    return history, sellers_of, tables


def brute_force(history, sellers_of, checkpoint_ts, seller_id):
    """The five history values for one (checkpoint time, primary seller), the simple way."""
    window_start = checkpoint_ts - timedelta(days=config.NETWORK_WINDOW_DAYS)
    seller_n = seller_late = seller_days = 0
    net_n = net_late = 0
    for order_id, delivered, is_late, days_late in history:
        if delivered >= checkpoint_ts:  # strictly before the checkpoint only
            continue
        if seller_id in sellers_of.get(order_id, ()):
            seller_n += 1
            seller_late += 1 if is_late else 0
            seller_days += days_late
        if delivered >= window_start:  # window start inclusive, end exclusive
            net_n += 1
            net_late += 1 if is_late else 0
    return {
        "seller_n_prior": seller_n,
        "seller_prior_late_rate": seller_late / seller_n if seller_n else None,
        "seller_prior_mean_delay_days": seller_days / seller_n if seller_n else None,
        "network_recent_n_30d": net_n,
        "network_recent_late_rate_30d": (
            net_late / net_n if net_n >= config.NETWORK_MIN_ORDERS else None
        ),
    }


@pytest.mark.parametrize("checkpoint", ["A", "B"])
def test_history_features_match_brute_force(world, checkpoint):
    history, sellers_of, tables = world
    rows = tables[checkpoint]
    sample = random.Random(SEED).sample(rows, SAMPLE_SIZE)
    assert len(sample) == SAMPLE_SIZE
    names = ["seller_n_prior", "seller_prior_late_rate", "seller_prior_mean_delay_days",
             "network_recent_n_30d", "network_recent_late_rate_30d"]  # fmt: skip
    for row in sample:
        order_id, checkpoint_ts, seller_id = row[0], row[1], row[2]
        expected = brute_force(history, sellers_of, checkpoint_ts, seller_id)
        actual = dict(zip(names, row[3:], strict=True))
        assert actual == expected, (order_id, actual, expected)


def test_sample_contains_new_sellers_and_busy_sellers(world):
    """The sample is not trivial: it has rows with no history and rows with history."""
    _, _, tables = world
    sample = random.Random(SEED).sample(tables["A"], SAMPLE_SIZE)
    n_prior = [row[3] for row in sample]
    assert any(n == 0 for n in n_prior)
    assert any(n > 0 for n in n_prior)
