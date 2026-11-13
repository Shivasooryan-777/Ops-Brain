"""Experiment R2: the intercept-only rolling recalibration."""

from datetime import datetime, timedelta

import numpy as np
import pandas as pd
import pytest

from opsbrain import config
from opsbrain.model import calibrate, recal_intercept
from opsbrain.model.calibrate import Platt

STATIC = Platt(1.0, 1.2)
SCRAMBLE_SEED = 7


def test_newton_recovers_a_known_intercept_shift():
    rng = np.random.default_rng(11)
    raw = rng.normal(-2.0, 1.0, 200000)
    y = rng.random(200000) < calibrate.sigmoid(0.7 + 1.2 * raw)  # true intercept 0.7, slope 1.2
    a = recal_intercept.fit_intercept_with_offset(raw, y, slope=1.2)
    assert a == pytest.approx(0.7, abs=0.05)  # stated tolerance: 0.05
    # at the solution the likelihood gradient is zero
    p = calibrate.sigmoid(a + 1.2 * raw)
    assert abs(float(np.sum(y - p))) < 1e-4


def test_newton_result_does_not_depend_on_the_start_value():
    rng = np.random.default_rng(12)
    raw = rng.normal(0, 1, 5000)
    y = rng.random(5000) < calibrate.sigmoid(-1.0 + 0.8 * raw)
    first = recal_intercept.fit_intercept_with_offset(raw, y, 0.8, start=0.0)
    second = recal_intercept.fit_intercept_with_offset(raw, y, 0.8, start=-3.0)
    assert first == pytest.approx(second, abs=1e-8)


def test_newton_raises_when_it_cannot_converge():
    raw = np.linspace(-1, 1, 50)
    with pytest.raises(recal_intercept.ConvergenceError):
        recal_intercept.fit_intercept_with_offset(raw, np.ones(50), slope=1.0)  # all late


def make_scores(n=6000, seed=3):
    """TEST/NEITHER rows delivered between 2017-11-01 and 2018-05-01."""
    rng = np.random.default_rng(seed)
    start = datetime(2017, 11, 1)
    offsets = pd.to_timedelta(rng.integers(0, 181 * 24 * 3600, n), unit="s")
    delivered = pd.Series(pd.Timestamp(start) + offsets)
    raw = rng.normal(-2.5, 1.0, n)
    y = (rng.random(n) < calibrate.sigmoid(-0.2 + 1.2 * raw)).astype(int)
    return pd.DataFrame({
        "delivered_ts": delivered, "purchase_ts": delivered - timedelta(days=6),
        "role": "TEST", "is_late": y, "raw": raw,
    })  # fmt: skip


def flipped(scores, mask):
    out = scores.copy()
    rng = np.random.default_rng(SCRAMBLE_SEED)
    change = mask.to_numpy() & (rng.random(len(out)) < 0.5)
    out.loc[change, "is_late"] = 1 - out.loc[change, "is_late"]
    return out


M_START = datetime(2018, 3, 1)


def test_no_peeking_labels_delivered_from_the_month_start_change_nothing():
    scores = make_scores()
    original = recal_intercept.intercept_calibrator(scores, M_START, STATIC)
    assert not original.fell_back
    scrambled = recal_intercept.intercept_calibrator(
        flipped(scores, scores["delivered_ts"] >= M_START), M_START, STATIC
    )
    assert original == scrambled  # a_m identical


def test_labels_inside_the_window_do_change_the_intercept():
    scores = make_scores()
    start, end = calibrate.window_bounds(M_START)
    inside = (scores["delivered_ts"] >= start) & (scores["delivered_ts"] < end)
    original = recal_intercept.intercept_calibrator(scores, M_START, STATIC)
    changed = recal_intercept.intercept_calibrator(flipped(scores, inside), M_START, STATIC)
    assert original.platt.intercept != changed.platt.intercept


def test_the_slope_used_is_exactly_the_static_slope():
    result = recal_intercept.intercept_calibrator(make_scores(), M_START, STATIC)
    assert result.platt.slope == STATIC.slope
    assert result.platt.intercept != STATIC.intercept


def test_fallback_to_static_below_the_minimum_number_of_positives():
    scores = make_scores()
    base = M_START - timedelta(days=5)
    rows = pd.DataFrame({
        "delivered_ts": [base] * 500, "purchase_ts": [base - timedelta(days=3)] * 500,
        "role": "TEST", "raw": -2.0,
        "is_late": [1] * (config.RECAL_MIN_POSITIVES - 1) + [0] * (500 - config.RECAL_MIN_POSITIVES + 1),
    })  # fmt: skip
    result = recal_intercept.intercept_calibrator(rows, M_START, STATIC)
    assert result.fell_back and result.platt == STATIC
    assert result.n_late == config.RECAL_MIN_POSITIVES - 1
    assert not recal_intercept.intercept_calibrator(scores, M_START, STATIC).fell_back


def test_window_start_inclusive_end_exclusive_and_never_before_train_cut():
    start, _ = calibrate.window_bounds(M_START)
    one = timedelta(seconds=1)
    times = [start - one, start, M_START - one, M_START]
    rows = pd.DataFrame({"delivered_ts": times, "role": "TEST", "is_late": 1, "raw": 0.0,
                         "purchase_ts": times})  # fmt: skip
    kept = recal_intercept.window_rows(rows, M_START)["delivered_ts"].tolist()
    assert kept == [start, M_START - one]
    first = datetime(2017, 12, 1)
    assert calibrate.window_bounds(first)[0] == config.TRAIN_CUT
    early = pd.DataFrame({"delivered_ts": [config.TRAIN_CUT - one, config.TRAIN_CUT],
                          "role": "NEITHER", "is_late": 1, "raw": 0.0,
                          "purchase_ts": [config.TRAIN_CUT - one, config.TRAIN_CUT]})  # fmt: skip
    assert len(recal_intercept.window_rows(early, first)) == 1


def test_only_test_and_neither_rows_are_in_the_window():
    base = M_START - timedelta(days=3)
    rows = pd.DataFrame({"delivered_ts": [base] * 4, "role": ["FIT", "VALID", "TEST", "NEITHER"],
                         "is_late": 1, "raw": 0.0, "purchase_ts": [base] * 4})  # fmt: skip
    assert recal_intercept.window_rows(rows, M_START)["role"].tolist() == ["TEST", "NEITHER"]


def test_november_is_static_only_and_probabilities_start_in_december():
    scores = make_scores()
    p, fallback, results = recal_intercept.intercept_probabilities(scores, STATIC)
    november = (scores["purchase_ts"] >= datetime(2017, 11, 1)) & (
        scores["purchase_ts"] < datetime(2017, 12, 1)
    )
    assert november.any() and p[november].isna().all()
    assert fallback[november].isna().all()
    assert len(results) == 9 and min(results) == datetime(2017, 12, 1)
    december_on = scores["purchase_ts"] >= datetime(2017, 12, 1)
    in_range = december_on & (scores["purchase_ts"] < datetime(2018, 9, 1))
    assert p[in_range].notna().all()
