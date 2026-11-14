"""Policies on tiny hand-made tables: ranking, thresholds, caps, costs, references, bootstrap."""

import numpy as np
import pandas as pd
import pytest

from opsbrain.model import policies as pol


def make_table() -> pd.DataFrame:
    """Day 1 has four orders, day 2 has two. checkpoint_ts decides the day (not purchase_ts)."""
    rows = [
        # order_id, checkpoint_ts, purchase_ts, is_late, p
        ("a", "2018-01-01 08:00", "2017-12-30 09:00", 1, 0.5),
        ("b", "2018-01-01 23:59", "2017-12-31 09:00", 0, 0.5),  # tie with a: a comes first
        ("c", "2018-01-01 12:00", "2018-01-01 01:00", 0, 0.2),
        ("d", "2018-01-01 00:00", "2018-01-01 00:00", 1, 0.9),
        ("e", "2018-01-02 00:00", "2018-01-01 22:00", 0, 0.3),  # purchased day 1, decided day 2
        ("f", "2018-01-02 18:00", "2018-01-02 10:00", 1, 0.1),
    ]
    frame = pd.DataFrame(rows, columns=["order_id", "checkpoint_ts", "purchase_ts", "is_late", "p"])
    frame["checkpoint_ts"] = pd.to_datetime(frame["checkpoint_ts"])
    return pol.add_decision_day(frame)


def flagged_ids(table, flags):
    return sorted(table.loc[np.asarray(flags), "order_id"])


def test_decision_day_is_the_date_of_checkpoint_ts():
    t = make_table()
    days = dict(zip(t["order_id"], t["day"].dt.strftime("%Y-%m-%d"), strict=True))
    assert days == {"a": "2018-01-01", "b": "2018-01-01", "c": "2018-01-01", "d": "2018-01-01",
                    "e": "2018-01-02", "f": "2018-01-02"}  # fmt: skip


def test_top_n_per_day_ties_by_order_id_and_small_days_flag_all():
    t = make_table()
    scores = t["p"].to_numpy()
    # N = 2: day 1 -> d (0.9) and the tie a/b broken by order_id -> a; day 2 has exactly 2 orders.
    assert flagged_ids(t, pol.flag_top_n_per_day(t, scores, 2)) == ["a", "d", "e", "f"]
    # N = 1: one per day
    assert flagged_ids(t, pol.flag_top_n_per_day(t, scores, 1)) == ["d", "e"]
    # N = 3: day 1 takes d, a, b; day 2 has fewer than N so both orders are flagged
    assert flagged_ids(t, pol.flag_top_n_per_day(t, scores, 3)) == ["a", "b", "d", "e", "f"]
    # N larger than every day: everything is flagged
    assert all(pol.flag_top_n_per_day(t, scores, 50))
    flags = pol.flag_top_n_per_day(t, scores, 2)
    per_day = pd.Series(flags).groupby(t["day"]).sum()
    assert (per_day <= 2).all()  # N is respected
    with pytest.raises(ValueError):
        pol.flag_top_n_per_day(t, scores, 0)


def test_p1_flags_exactly_the_rows_with_p_at_least_pstar():
    t = make_table()
    flags = pol.flag_threshold(t["p"], 0.5)
    assert flagged_ids(t, flags) == ["a", "b", "d"]  # 0.5 itself is flagged
    assert flagged_ids(t, pol.flag_threshold(t["p"], 0.95)) == []


def test_p3_is_the_top_n_among_the_p1_flags():
    t = make_table()
    scores = t["p"].to_numpy()
    p1 = pol.flag_threshold(scores, 0.5)
    p3 = pol.flag_threshold_with_cap(t, scores, 0.5, 2)
    assert flagged_ids(t, p3) == ["a", "d"]  # d, then a (tie a/b by id); day 2 has no P1 flag
    assert not (p3 & ~p1).any()  # P3 is always a subset of P1
    assert flagged_ids(t, pol.flag_threshold_with_cap(t, scores, 0.5, 1)) == ["d"]
    assert flagged_ids(t, pol.flag_threshold_with_cap(t, scores, 0.5, 9)) == ["a", "b", "d"]
    assert pol.policy_flags(t, scores, "P3", 0.5, 2).tolist() == p3.tolist()
    with pytest.raises(ValueError):
        pol.policy_flags(t, scores, "P9", 0.5, 2)


# ---------------------------------------------------------------- cost formula


def test_cost_formula_with_rescue_rates():
    # tp = 2, fp = 1, fn = 1, false alarm 1, missed late 10
    assert pol.policy_cost(2, 1, 1, 1.0, 10.0, 1.0) == pytest.approx(1 + 10 * 1)
    assert pol.policy_cost(2, 1, 1, 1.0, 10.0, 0.5) == pytest.approx(1 + 10 * (1 + 0.5 * 2))
    assert pol.policy_cost(2, 1, 1, 1.0, 10.0, 0.25) == pytest.approx(1 + 10 * (1 + 0.75 * 2))


def test_totals_and_headline_row_by_hand():
    t = make_table()
    flags = pol.flag_top_n_per_day(t, t["p"].to_numpy(), 2)  # flags a, d, e, f
    tally = pol.day_tally(t, flags)
    s = pol.totals(tally)
    # late orders: a, d, f. Flagged: a, d, e, f -> tp = 3 (a, d, f), fp = 1 (e), fn = 0
    assert (s["n"], s["late"], s["flagged"], s["tp"], s["fp"], s["fn"], s["tn"]) == (
        6,
        3,
        4,
        3,
        1,
        0,
        2,
    )
    head = pol.headline_row(s, 1.0, 10.0, 1.0)
    assert head["precision"] == pytest.approx(3 / 4)
    assert head["recall"] == pytest.approx(1.0)
    assert head["false_alarm_rate"] == pytest.approx(1 / 3)  # 1 false alarm among 3 on-time
    assert head["cost_per_order"] == pytest.approx(1.0 / 6)  # only the one false alarm costs
    assert head["saving_per_order"] == pytest.approx((10 * 3 - 1.0) / 6)
    assert head["flags_per_day"] == pytest.approx(4 / 2)


def test_flag_none_and_flag_all_costs():
    t = make_table()
    base = pol.day_tally(t, np.zeros(len(t), dtype=bool))
    none = pol.totals(pol.tally_flag_none(base))
    every = pol.totals(pol.tally_flag_all(base))
    assert none["flagged"] == 0 and every["flagged"] == 6
    fa, ml = 1.0, 10.0
    assert pol.cost_of_totals(none, fa, ml, 1.0) == pytest.approx(ml * 3)  # 3 late orders missed
    assert pol.cost_of_totals(every, fa, ml, 1.0) == pytest.approx(fa * 3)  # 3 on-time flagged
    assert pol.cost_of_totals(every, fa, ml, 0.5) == pytest.approx(fa * 3 + ml * 0.5 * 3)
    assert pol.headline_row(none, fa, ml, 1.0)["saving_per_order"] == pytest.approx(0.0)


def test_random_policy_expected_precision_is_the_days_late_share():
    t = make_table()
    flags = pol.flag_top_n_per_day(t, t["p"].to_numpy(), 1)  # d (day 1), e (day 2)
    random_tally = pol.tally_random_same_volume(pol.day_tally(t, flags))
    # day 1 late share = 2/4, day 2 late share = 1/2: expected true positives 1 x 0.5 + 1 x 0.5
    assert random_tally["tp"].tolist() == pytest.approx([0.5, 0.5])
    assert random_tally["flagged"].tolist() == [1, 1]
    s = pol.totals(random_tally)
    assert s["tp"] / s["flagged"] == pytest.approx(0.5)
    # one day only: precision equals that day's late share
    day1 = t[t["day"] == t["day"].min()]
    one = pol.tally_random_same_volume(
        pol.day_tally(day1, pol.flag_top_n_per_day(day1, day1["p"], 3))
    )
    assert one["tp"].iloc[0] / one["flagged"].iloc[0] == pytest.approx(2 / 4)


def test_sensitivity_grid_has_exactly_nine_combinations():
    grid = pol.sensitivity_grid(1.0, 8.0, [0.5, 1.0, 2.0])
    assert len(grid) == 9
    assert len({(g["fa_mult"], g["ml_mult"]) for g in grid}) == 9
    assert {(g["fa"], g["ml"]) for g in grid} >= {(0.5, 4.0), (1.0, 8.0), (2.0, 16.0)}


# ---------------------------------------------------------------- the day-block bootstrap


def toy_tally(days: int = 30) -> pd.DataFrame:
    """A deterministic toy: day i has 20 orders, 2 + (i % 3) late, 5 flagged, tp = i % 3."""
    rows = [
        {"n": 20.0, "late": 2.0 + i % 3, "flagged": 5.0, "tp": float(i % 3)} for i in range(days)
    ]
    return pd.DataFrame(rows, index=pd.date_range("2018-01-01", periods=days))


def test_bootstrap_is_deterministic_and_contains_the_point_estimate():
    tally = toy_tally()
    first = pol.day_block_bootstrap(tally, pol.stat_precision, reps=300, seed=7)
    second = pol.day_block_bootstrap(tally, pol.stat_precision, reps=300, seed=7)
    assert first == second
    point, low, high = first
    assert point == pytest.approx(tally["tp"].sum() / tally["flagged"].sum())
    assert low <= point <= high
    other = pol.day_block_bootstrap(tally, pol.stat_precision, reps=300, seed=8)
    assert other != first  # a different seed gives different draws
    saving = pol.day_block_bootstrap(
        tally, pol.stat_saving_per_order(1.0, 9.0, 1.0), reps=300, seed=7
    )
    assert saving[1] <= saving[0] <= saving[2]


def test_bootstrap_uses_config_defaults_and_one_day_has_no_interval():
    tally = toy_tally(10)
    assert pol.day_block_bootstrap(tally, pol.stat_recall) == pol.day_block_bootstrap(
        tally, pol.stat_recall, reps=1000, seed=42
    )
    point, low, high = pol.day_block_bootstrap(tally.iloc[:1], pol.stat_recall)
    assert np.isnan(low) and np.isnan(high) and not np.isnan(point)
