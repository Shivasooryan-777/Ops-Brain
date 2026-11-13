"""Rolling diagnostics R1: a non-positive slope reverses the ranking inside a month."""

from datetime import datetime, timedelta

import numpy as np
import pandas as pd
import pytest

from opsbrain.model import calibrate, recal_diagnostics
from opsbrain.model.calibrate import Platt

STATIC = Platt(1.0, 1.0)
M_START = datetime(2018, 3, 1)


def build(window_sign: float, seed=21):
    """Window rows (delivered before March) with the given score/outcome relation, plus March
    TEST rows (purchased in March) where a higher score DOES mean more late orders."""
    rng = np.random.default_rng(seed)
    n = 6000
    raw_w = rng.normal(-2.5, 1.0, n)
    y_w = rng.random(n) < calibrate.sigmoid(-2.0 + window_sign * 1.0 * (raw_w + 2.5))
    delivered_w = M_START - pd.to_timedelta(rng.integers(3600, 40 * 24 * 3600, n), unit="s")
    window = pd.DataFrame({"delivered_ts": delivered_w, "purchase_ts": delivered_w - timedelta(days=5),
                           "role": "NEITHER", "is_late": y_w.astype(int), "raw": raw_w})  # fmt: skip
    raw_m = rng.normal(-2.5, 1.0, n)
    y_m = rng.random(n) < calibrate.sigmoid(-2.0 + 1.0 * (raw_m + 2.5))
    purchase_m = M_START + pd.to_timedelta(rng.integers(0, 28 * 24 * 3600, n), unit="s")
    month = pd.DataFrame({"delivered_ts": purchase_m + timedelta(days=6), "purchase_ts": purchase_m,
                          "role": "TEST", "is_late": y_m.astype(int), "raw": raw_m})  # fmt: skip
    return pd.concat([window, month], ignore_index=True)


def march_row(rows):
    return next(r for r in rows if r["month"] == "2018-03")


def test_negative_slope_is_flagged_and_reverses_the_ranking_in_the_month():
    rows = recal_diagnostics.monthly_diagnostics(build(window_sign=-1.0), STATIC)
    march = march_row(rows)
    assert not march["fell_back"]
    assert march["slope"] <= 0
    assert march["flag"] == recal_diagnostics.FLAG == "SLOPE_NOT_POSITIVE"
    assert march["auc_raw"] > 0.6  # the raw score ranks the March orders well ...
    assert march["auc_rolling"] < march["auc_raw"]  # ... the calibrator destroys that
    assert march["auc_rolling"] == pytest.approx(1 - march["auc_raw"], abs=1e-9)
    assert "2018-03" in recal_diagnostics.reversed_months(rows)


def test_positive_slope_is_not_flagged():
    rows = recal_diagnostics.monthly_diagnostics(build(window_sign=1.0), STATIC)
    march = march_row(rows)
    assert march["slope"] > 0 and march["flag"] == ""
    assert march["auc_rolling"] == pytest.approx(march["auc_raw"], abs=1e-9)
    assert "2018-03" not in recal_diagnostics.reversed_months(rows)


def test_table_has_the_requested_columns_and_values():
    scores = build(window_sign=1.0)
    march = march_row(recal_diagnostics.monthly_diagnostics(scores, STATIC))
    for key in ("window_rows", "window_positives", "window_late_rate", "month_late_rate",
                "intercept", "slope", "flag", "auc_raw", "auc_rolling"):  # fmt: skip
        assert key in march
    window = scores[scores["role"] == "NEITHER"]
    assert march["window_rows"] == len(window)
    assert march["window_positives"] == int(window["is_late"].sum())
    assert march["window_late_rate"] == pytest.approx(window["is_late"].mean())
    month = scores[scores["role"] == "TEST"]
    assert march["month_late_rate"] == pytest.approx(month["is_late"].mean())


def test_months_without_data_fall_back_without_flag():
    rows = recal_diagnostics.monthly_diagnostics(build(window_sign=1.0), STATIC)
    assert len(rows) == 9
    december = rows[0]
    assert december["month"] == "2017-12" and december["fell_back"]
    assert december["slope"] == STATIC.slope and december["flag"] == ""


def test_raw_score_from_a_stored_probability_is_the_clipped_logit():
    p = np.array([0.0, 0.001, 0.5, 0.9, 1.0])
    raw = recal_diagnostics.raw_from_probability(p)
    assert raw[2] == pytest.approx(0.0)
    assert raw[0] == pytest.approx(raw[1])  # 0.0 is clipped to 0.001
    assert raw[4] == pytest.approx(-raw[0])  # 1.0 is clipped to 0.999
    assert raw[3] == pytest.approx(np.log(0.9 / 0.1))
