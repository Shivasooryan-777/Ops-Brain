"""Black Friday windows: no overlap, inside TEST, one window per row, busiest day, daily table."""

from datetime import date, timedelta

import pandas as pd
import pytest

from opsbrain import config
from opsbrain.model import ops_data, stress
from opsbrain.model import policies as pol
from opsbrain.store.db import get_connection

BF = config.BLACK_FRIDAY_DATE


def test_windows_do_not_overlap_and_lie_inside_the_test_period():
    assert not stress.windows_overlap()
    first_test_day = config.TRAIN_CUT.date()
    last_test_day = (config.TEST_END_EXCLUSIVE - timedelta(days=1)).date()
    for _, first, last in stress.windows():
        assert first <= last
        assert first_test_day <= first and last <= last_test_day
    # the windows are in time order and Black Friday is inside the middle one
    names = stress.windows()
    assert names[0][2] < names[1][1] and names[1][2] < names[2][1]
    assert config.BF_WINDOW[0] <= BF <= config.BF_WINDOW[1]


def test_the_overlap_check_catches_overlapping_windows(monkeypatch):
    monkeypatch.setattr(config, "BF_WINDOW", (date(2017, 11, 15), date(2017, 11, 30)))
    assert stress.windows_overlap()


@pytest.mark.parametrize("checkpoint", ["A", "B"])
def test_each_test_row_is_in_at_most_one_window(checkpoint):
    t = pol.add_decision_day(ops_data.load_eval_table(checkpoint))
    hits = sum(
        stress.day_mask(t["day"], first, last).astype(int) for _, first, last in stress.windows()
    )
    assert hits.max() == 1 and hits.min() == 0  # never two windows; some rows are in none
    named = t["day"].map(stress.window_of)
    assert (named.notna().to_numpy() == (hits == 1)).all()


def test_busiest_purchase_day_computed_independently_from_silver_is_black_friday():
    con = get_connection(config.OLIST_SILVER_DB, read_only=True)
    try:
        rows = con.execute("SELECT order_purchase_timestamp FROM orders").df()
    finally:
        con.close()
    counts = rows["order_purchase_timestamp"].dt.date.value_counts()
    assert counts.index[0] == BF
    assert counts.iloc[0] > counts.iloc[1]
    con = get_connection(config.OLIST_SILVER_DB, read_only=True)
    try:
        assert stress.busiest_purchase_days(con)[0] == (BF, int(counts.iloc[0]))
    finally:
        con.close()


@pytest.mark.parametrize("checkpoint", ["A", "B"])
def test_the_daily_table_covers_every_day_once(checkpoint):
    t = pol.add_decision_day(ops_data.load_eval_table(checkpoint))
    flags = pol.flag_top_n_per_day(t, t["p"].to_numpy(), 25)
    daily = stress.daily_table(t, flags)
    days = [row["day"] for row in daily]
    expected = pd.date_range(stress.DAILY_START, stress.DAILY_END).date.tolist()
    assert days == expected  # every day once, in order
    assert len(set(days)) == len(days)
    in_range = t[
        (t["day"] >= pd.Timestamp(stress.DAILY_START))
        & (t["day"] <= pd.Timestamp(stress.DAILY_END))
    ]
    assert sum(row["orders"] for row in daily) == len(in_range)
