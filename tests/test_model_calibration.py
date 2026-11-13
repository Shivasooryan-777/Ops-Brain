"""Calibration: Platt scaling, ECE, slope and intercept, the rolling window and its fall-back."""

from datetime import datetime, timedelta

import numpy as np
import pandas as pd
import pytest

from opsbrain import config
from opsbrain.model import calibrate, metrics
from opsbrain.model.calibrate import Platt


def test_platt_gives_slope_below_one_for_an_overconfident_score():
    rng = np.random.default_rng(1)
    raw = rng.normal(0, 3, 30000)  # the score claims large log-odds ...
    y = rng.random(30000) < calibrate.sigmoid(0.3 * raw)  # ... but the truth is much flatter
    platt = calibrate.fit_platt(raw, y)
    assert platt.slope < 0.5  # about 0.3
    assert platt.slope > 0.15


def test_platt_recovers_known_parameters():
    rng = np.random.default_rng(2)
    raw = rng.normal(0, 1, 50000)
    y = rng.random(50000) < calibrate.sigmoid(-1.0 + 2.0 * raw)
    platt = calibrate.fit_platt(raw, y)
    assert platt.intercept == pytest.approx(-1.0, abs=0.1)
    assert platt.slope == pytest.approx(2.0, abs=0.1)


def test_platt_needs_both_classes():
    with pytest.raises(ValueError):
        calibrate.fit_platt([0.1, 0.2, 0.3], [0, 0, 0])


def test_ece_by_hand():
    # 2 equal-frequency bins: [0.1, 0.2] (observed 0) and [0.6, 0.9] (observed 1)
    # ECE = 2/4 x |0.15 - 0| + 2/4 x |0.75 - 1| = 0.075 + 0.125 = 0.2
    value = metrics.ece([0, 0, 1, 1], [0.1, 0.2, 0.6, 0.9], n_bins=2)
    assert value == pytest.approx(0.2)


def test_reliability_table_by_hand():
    table = metrics.reliability_table([0, 0, 1, 1], [0.1, 0.2, 0.6, 0.9], n_bins=2)
    assert [r["n"] for r in table] == [2, 2]
    assert table[0]["mean_pred"] == pytest.approx(0.15) and table[0]["observed"] == 0.0
    assert table[1]["mean_pred"] == pytest.approx(0.75) and table[1]["observed"] == 1.0


def test_equal_frequency_bins_have_near_equal_counts_and_partition_the_rows():
    p = np.random.default_rng(3).random(1003)
    bins = metrics.equal_frequency_bins(p, 10)
    sizes = [len(b) for b in bins]
    assert max(sizes) - min(sizes) <= 1
    assert sorted(np.concatenate(bins).tolist()) == list(range(1003))
    # the bins are ordered by predicted probability
    means = [p[b].mean() for b in bins]
    assert means == sorted(means)


def test_perfectly_calibrated_scores_have_slope_one_and_intercept_zero():
    rng = np.random.default_rng(4)
    p = rng.uniform(0.02, 0.4, 300000)
    y = rng.random(300000) < p  # calibrated by construction
    slope, intercept = metrics.calibration_slope_intercept(y, p)
    assert slope == pytest.approx(1.0, abs=0.05)  # stated tolerance: 0.05
    assert intercept == pytest.approx(0.0, abs=0.05)
    assert metrics.ece(y, p, 10) < 0.01


def test_slope_and_intercept_are_undefined_for_a_constant_prediction():
    assert metrics.calibration_slope_intercept([0, 1, 0, 1], [0.3] * 4) == (None, None)
    assert metrics.calibration_slope_intercept([1, 1, 1], [0.1, 0.5, 0.9]) == (None, None)


# ---------------------------------------------------------------- the rolling window


STATIC = Platt(-3.0, 1.5)


def make_scores(rows):
    """rows: (delivered_ts, is_late, role). Raw scores are random but fixed."""
    rng = np.random.default_rng(5)
    return pd.DataFrame({
        "delivered_ts": [r[0] for r in rows], "is_late": [r[1] for r in rows],
        "role": [r[2] for r in rows], "raw": rng.normal(-2, 1, len(rows)),
        "purchase_ts": [r[0] - timedelta(days=5) for r in rows],
    })  # fmt: skip


def test_window_bounds_start_inclusive_end_exclusive_and_never_before_train_cut():
    start, end = calibrate.window_bounds(datetime(2018, 3, 1))
    assert end == datetime(2018, 3, 1)
    assert start == datetime(2018, 3, 1) - timedelta(days=config.RECAL_WINDOW_DAYS)
    first_start, _ = calibrate.window_bounds(datetime(2017, 12, 1))
    assert first_start == config.TRAIN_CUT  # 60 days back would be earlier than TRAIN_CUT


def test_window_counts_respect_the_bounds_and_the_roles():
    m_start = datetime(2018, 3, 1)
    start, _ = calibrate.window_bounds(m_start)
    one = timedelta(seconds=1)
    rows = [
        (start - one, 1, "TEST"),  # just before the window: not counted
        (start, 1, "TEST"),  # exactly at the start: counted
        (m_start - one, 0, "NEITHER"),  # just before the end: counted
        (m_start, 1, "TEST"),  # exactly at the end: NOT counted
        (m_start + timedelta(days=3), 1, "TEST"),  # after: not counted
        (start + timedelta(days=1), 1, "FIT"),  # a FIT row is never used
        (start + timedelta(days=1), 0, "VALID"),  # a VALID row is never used
    ]
    result = calibrate.rolling_calibrator(make_scores(rows), m_start, STATIC)
    assert (result.n_late, result.n_on_time) == (1, 1)
    assert result.window_start == start and result.window_end == m_start


def test_first_window_never_reaches_before_train_cut():
    m_start = datetime(2017, 12, 1)
    rows = [(config.TRAIN_CUT - timedelta(seconds=1), 1, "NEITHER"),
            (config.TRAIN_CUT, 1, "NEITHER")]  # fmt: skip
    result = calibrate.rolling_calibrator(make_scores(rows), m_start, STATIC)
    assert result.n_late == 1  # only the row at TRAIN_CUT


def window_rows(m_start, n_late, n_on_time):
    base = m_start - timedelta(days=10)
    return [(base, 1, "TEST")] * n_late + [(base, 0, "TEST")] * n_on_time


def test_falls_back_to_static_when_positives_are_below_the_minimum():
    m_start = datetime(2018, 3, 1)
    scores = make_scores(window_rows(m_start, config.RECAL_MIN_POSITIVES - 1, 500))
    result = calibrate.rolling_calibrator(scores, m_start, STATIC)
    assert result.fell_back and result.platt == STATIC


def test_falls_back_to_static_when_on_time_orders_are_below_the_minimum():
    m_start = datetime(2018, 3, 1)
    scores = make_scores(window_rows(m_start, 500, config.RECAL_MIN_POSITIVES - 1))
    assert calibrate.rolling_calibrator(scores, m_start, STATIC).fell_back


def test_fits_a_new_calibrator_at_exactly_the_minimum():
    m_start = datetime(2018, 3, 1)
    n = config.RECAL_MIN_POSITIVES
    scores = make_scores(window_rows(m_start, n, n))
    result = calibrate.rolling_calibrator(scores, m_start, STATIC)
    assert not result.fell_back
    assert result.platt != STATIC


def test_rolling_months_are_2017_12_to_2018_08():
    months = calibrate.rolling_months()
    assert months[0] == datetime(2017, 12, 1) and months[-1] == datetime(2018, 8, 1)
    assert len(months) == 9


def test_rolling_probabilities_are_undefined_before_december_and_outside_test():
    m = datetime(2018, 1, 15)
    rows = window_rows(datetime(2018, 1, 1), 150, 400) + window_rows(datetime(2018, 2, 1), 150, 400)
    scores = make_scores(rows)
    scores["role"] = "TEST"
    n = len(scores)
    scores["purchase_ts"] = [datetime(2017, 11, 15)] * 300 + [m] * (n - 300)
    scores.loc[0, "role"] = "NEITHER"  # not a TEST row: no rolling probability
    p, fallback, results = calibrate.rolling_probabilities(scores, STATIC)
    assert p.iloc[1:300].isna().all()  # November purchases: static only, so not defined
    assert p.iloc[0:1].isna().all()  # a NEITHER row
    assert p.iloc[300:].notna().all()  # January purchases
    assert fallback.iloc[1:300].isna().all() and fallback.iloc[600] in (True, False)
    assert len(results) == 9
