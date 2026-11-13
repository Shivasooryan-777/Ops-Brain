"""Calibration: Platt scaling (static) and the rolling recalibration experiment (no peeking).

Platt scaling = an unpenalised logistic regression of the outcome on the model's raw score
(log-odds). It has two numbers: an intercept and a slope.
"""

from datetime import datetime, timedelta
from typing import NamedTuple

import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression

from opsbrain import config


class Platt(NamedTuple):
    intercept: float
    slope: float


def fit_platt(raw_scores, y_true) -> Platt:
    """Fit Platt scaling on raw log-odds. Needs both classes."""
    x = np.asarray(raw_scores, dtype=float).reshape(-1, 1)
    y = np.asarray(y_true, dtype=int)
    if len(set(y.tolist())) < 2:
        raise ValueError("Platt scaling needs both late and on-time orders")
    model = LogisticRegression(C=np.inf, max_iter=1000).fit(x, y)
    return Platt(float(model.intercept_[0]), float(model.coef_[0][0]))


def sigmoid(z):
    return 1.0 / (1.0 + np.exp(-np.asarray(z, dtype=float)))


def apply_platt(raw_scores, platt: Platt):
    """Calibrated probability = sigmoid(intercept + slope x raw score)."""
    return sigmoid(platt.intercept + platt.slope * np.asarray(raw_scores, dtype=float))


# ---------------------------------------------------------------- rolling recalibration


def month_start(year: int, month: int) -> datetime:
    return datetime(year, month, 1)


def next_month(day: datetime) -> datetime:
    return datetime(day.year + (day.month == 12), day.month % 12 + 1, 1)


def rolling_months() -> list:
    """First instant of every TEST month that gets a rolling calibrator: 2017-12 to 2018-08."""
    months, day = [], datetime(2017, 12, 1)
    while day < config.TEST_END_EXCLUSIVE:
        months.append(day)
        day = next_month(day)
    return months


def window_bounds(m_start: datetime) -> tuple:
    """[start, end) of the labels a month's calibrator may use. Start is never before TRAIN_CUT."""
    start = max(m_start - timedelta(days=config.RECAL_WINDOW_DAYS), config.TRAIN_CUT)
    return start, m_start


class RollingResult(NamedTuple):
    platt: Platt
    fell_back: bool  # True = the static calibrator was used because the window was too small
    n_late: int
    n_on_time: int
    window_start: datetime
    window_end: datetime


def rolling_calibrator(scores: pd.DataFrame, m_start: datetime, static: Platt) -> RollingResult:
    """The calibrator for the month starting at m_start, from past labels only.

    `scores` needs the columns raw, is_late, delivered_ts and role. Only rows with role TEST or
    NEITHER and delivered in [window start, m_start) are used (start inclusive, end exclusive).
    """
    start, end = window_bounds(m_start)
    delivered = scores["delivered_ts"]
    use = scores["role"].isin(["TEST", "NEITHER"]) & (delivered >= start) & (delivered < end)
    window = scores[use]
    n_late = int((window["is_late"] == 1).sum())
    n_on_time = int((window["is_late"] == 0).sum())
    if n_late < config.RECAL_MIN_POSITIVES or n_on_time < config.RECAL_MIN_POSITIVES:
        return RollingResult(static, True, n_late, n_on_time, start, end)
    platt = fit_platt(window["raw"], window["is_late"])
    return RollingResult(platt, False, n_late, n_on_time, start, end)


def rolling_probabilities(scores: pd.DataFrame, static: Platt) -> tuple:
    """Rolling-calibrated probability for every TEST row purchased from 2017-12 on.

    Returns (p_rolling, fallback) as Series aligned to `scores`: NaN / None where not defined
    (not a TEST row, or purchased before 2017-12), plus a dict month -> RollingResult.
    November 2017 uses the static calibrator only, so it is not defined here.
    """
    p = pd.Series(np.nan, index=scores.index, dtype=float)
    fallback = pd.Series([None] * len(scores), index=scores.index, dtype=object)
    results = {}
    for m_start in rolling_months():
        result = rolling_calibrator(scores, m_start, static)
        results[m_start] = result
        in_month = (
            (scores["role"] == "TEST")
            & (scores["purchase_ts"] >= m_start)
            & (scores["purchase_ts"] < next_month(m_start))
        )
        p[in_month] = apply_platt(scores.loc[in_month, "raw"], result.platt)
        fallback[in_month] = result.fell_back
    return p, fallback, results
