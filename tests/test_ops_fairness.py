"""Fairness tables: partitions, counts, Wilson intervals, ratios and the 'notable' heuristic."""

import math

import numpy as np
import pandas as pd
import pytest

from opsbrain import config
from opsbrain.model import fairness, ops_data

Z = 1.959964


def tiny_table() -> pd.DataFrame:
    """North: 4 orders (1 late); South: 4 orders (2 late). P2 flags and P1 flags are given."""
    return pd.DataFrame({
        "customer_region": ["North"] * 4 + ["South"] * 4,
        "is_late": [1, 0, 0, 0, 1, 1, 0, 0],
        "p": [0.9, 0.8, 0.1, 0.1, 0.2, 0.3, 0.4, 0.1],
    })  # fmt: skip


FLAG2 = np.array([1, 1, 0, 0, 0, 0, 1, 0], dtype=bool)
FLAG1 = np.array([1, 1, 0, 0, 0, 1, 1, 0], dtype=bool)


def test_wilson_matches_hand_values():
    low, high = fairness.wilson_interval(0, 10)
    assert low == pytest.approx(0.0, abs=1e-12)
    assert high == pytest.approx(Z * Z / (10 + Z * Z), abs=1e-5)  # the k = 0 closed form
    low, high = fairness.wilson_interval(5, 10)
    assert (low, high) == pytest.approx((0.2366, 0.7634), abs=1e-3)
    assert low + high == pytest.approx(1.0)  # symmetric around one half
    assert all(math.isnan(x) for x in fairness.wilson_interval(0, 0))


def test_group_table_rates_and_ratios_by_hand():
    out = fairness.group_table(tiny_table(), FLAG2, FLAG1, "customer_region", ["North", "South"])
    overall, (north, south) = out["overall"], out["rows"]
    # overall: 8 orders, 3 late, 3 flagged, 1 true positive, 2 false alarms among 5 on time
    assert overall["flag_rate"]["rate"] == pytest.approx(3 / 8)
    assert overall["recall"]["rate"] == pytest.approx(1 / 3)
    assert overall["false_alarm_rate"]["rate"] == pytest.approx(2 / 5)
    assert north["flag_rate"]["rate"] == pytest.approx(2 / 4)
    assert north["flag_rate_ratio"] == pytest.approx((2 / 4) / (3 / 8))
    assert north["recall"]["rate"] == pytest.approx(1.0)
    assert north["recall_ratio"] == pytest.approx(3.0)
    assert north["false_alarm_rate_ratio"] == pytest.approx((1 / 3) / (2 / 5))
    assert south["flag_rate_ratio"] == pytest.approx((1 / 4) / (3 / 8))
    assert south["recall"]["rate"] == pytest.approx(0.0)
    assert south["recall_ratio"] == pytest.approx(0.0)
    assert south["false_alarm_rate"]["rate"] == pytest.approx(1 / 2)
    assert south["false_alarm_rate_ratio"] == pytest.approx((1 / 2) / (2 / 5))
    # gap = mean predicted minus observed late rate
    assert north["gap"] == pytest.approx(np.mean([0.9, 0.8, 0.1, 0.1]) - 0.25)
    assert north["late_rate"]["low"] == pytest.approx(fairness.wilson_interval(1, 4)[0])
    # every group here is far below 1,000 orders, so nothing is notable
    assert north["notable"] == [] and south["notable"] == []


def test_groups_partition_the_rows_and_flag_counts_add_up():
    out = fairness.group_table(tiny_table(), FLAG2, FLAG1, "customer_region", ["North", "South"])
    rows = out["rows"]
    assert sum(r["n"] for r in rows) == out["overall"]["n"] == 8
    assert sum(r["flag_rate"]["k"] for r in rows) == out["overall"]["flag_rate"]["k"]
    assert sum(r["p1_flagged"] for r in rows) == out["overall"]["p1_flagged"]
    assert sum(r["p1_flagged_late"] for r in rows) == out["overall"]["p1_flagged_late"]
    assert sum(r["recall"]["k"] for r in rows) == out["overall"]["recall"]["k"]


def test_notable_fires_only_outside_the_band_and_with_enough_orders():
    n = fairness.NOTABLE_MIN_ORDERS
    assert fairness.is_notable(0.79, n) and fairness.is_notable(1.26, n)
    assert not fairness.is_notable(0.8, n) and not fairness.is_notable(1.25, n)  # edges are inside
    assert not fairness.is_notable(1.0, n)
    assert not fairness.is_notable(0.1, n - 1)  # too few orders
    assert not fairness.is_notable(3.0, 5)
    assert not fairness.is_notable(float("nan"), n)
    assert not fairness.is_notable(None, n)
    assert (fairness.NOTABLE_LOW, fairness.NOTABLE_HIGH, fairness.NOTABLE_MIN_ORDERS) == (
        0.8,
        1.25,
        1000,
    )


def test_states_to_show_uses_the_minimum_and_always_adds_al():
    states = ["SP"] * fairness.STATE_MIN_ORDERS + ["RJ"] * (fairness.STATE_MIN_ORDERS - 1) + ["AL"]
    shown = fairness.states_to_show(pd.DataFrame({"customer_state": states}))
    assert shown == ["AL", "SP"]


@pytest.mark.parametrize("checkpoint", ["A", "B"])
def test_real_region_groups_partition_the_test_rows(checkpoint):
    """Real data (fails if it is missing): the five regions cover every TEST row exactly once."""
    table = ops_data.load_eval_table(checkpoint)
    names = fairness.region_names()
    assert names == list(config.BRAZIL_REGIONS)
    assert table["customer_region"].isin(names).all()
    counts = table["customer_region"].value_counts()
    assert counts.sum() == len(table)
    assert sorted(counts.index) == sorted(names)
