"""Experiment R2: intercept-only rolling recalibration (ONE declared variant).

Calibrated log-odds for month m = a_m + s x raw_score. The slope s is the SLOPE of the static
Platt calibrator (fitted on VALID, from the model card) and stays fixed. Only the intercept a_m is
re-estimated each month, by maximum likelihood on the window rows, with s x raw_score as a fixed
offset. The window rule is exactly the 2.3 rule (calibrate.window_bounds): RECAL_WINDOW_DAYS days,
never before TRAIN_CUT, only labels delivered strictly before the month starts, rows with role
TEST or NEITHER. With fewer than RECAL_MIN_POSITIVES late or on-time rows, the static calibrator
is used and the month is flagged. November 2017 uses the static calibrator only.
"""

import numpy as np
import pandas as pd

from opsbrain import config
from opsbrain.model.calibrate import (
    Platt,
    RollingResult,
    apply_platt,
    next_month,
    rolling_months,
    sigmoid,
    window_bounds,
)

NEWTON_TOLERANCE = 1e-10
NEWTON_MAX_ITERATIONS = 100


class ConvergenceError(Exception):
    """The Newton iteration did not converge."""


def fit_intercept_with_offset(raw_scores, y_true, slope: float, start: float = 0.0) -> float:
    """Maximum-likelihood intercept a of: P(late) = sigmoid(a + slope x raw_score).

    A one-dimensional Newton iteration in numpy, started at `start` (the calibrator passes the
    static intercept, which depends on no window label). Raises ConvergenceError if the step does not
    fall below NEWTON_TOLERANCE within NEWTON_MAX_ITERATIONS iterations.
    """
    offset = float(slope) * np.asarray(raw_scores, dtype=float)
    y = np.asarray(y_true, dtype=float)
    a = float(start)
    for _ in range(NEWTON_MAX_ITERATIONS):
        p = sigmoid(a + offset)
        gradient = float(np.sum(y - p))
        information = float(np.sum(p * (1.0 - p)))
        if information <= 0.0 or not np.isfinite(information):
            raise ConvergenceError("the likelihood has no curvature (all probabilities 0 or 1)")
        step = gradient / information
        a += step
        if not np.isfinite(a):
            raise ConvergenceError("the intercept became infinite")
        if abs(step) < NEWTON_TOLERANCE:
            return float(a)
    raise ConvergenceError(f"no convergence after {NEWTON_MAX_ITERATIONS} iterations")


def window_rows(scores: pd.DataFrame, m_start) -> pd.DataFrame:
    """Rows a month's calibrator may use: TEST/NEITHER rows delivered in [start, m_start)."""
    start, end = window_bounds(m_start)
    delivered = scores["delivered_ts"]
    use = scores["role"].isin(["TEST", "NEITHER"]) & (delivered >= start) & (delivered < end)
    return scores[use]


def intercept_calibrator(scores: pd.DataFrame, m_start, static: Platt) -> RollingResult:
    """The R2 calibrator for the month starting at m_start (slope = the static slope)."""
    start, end = window_bounds(m_start)
    window = window_rows(scores, m_start)
    n_late = int((window["is_late"] == 1).sum())
    n_on_time = int((window["is_late"] == 0).sum())
    if n_late < config.RECAL_MIN_POSITIVES or n_on_time < config.RECAL_MIN_POSITIVES:
        return RollingResult(static, True, n_late, n_on_time, start, end)
    a = fit_intercept_with_offset(
        window["raw"], window["is_late"], static.slope, start=static.intercept
    )
    return RollingResult(Platt(a, static.slope), False, n_late, n_on_time, start, end)


def intercept_probabilities(scores: pd.DataFrame, static: Platt) -> tuple:
    """R2 probability for every TEST row purchased from 2017-12 on (NaN / None elsewhere).

    Returns (p_r2, fallback, results): two Series aligned to `scores` and a dict month -> result.
    """
    p = pd.Series(np.nan, index=scores.index, dtype=float)
    fallback = pd.Series([None] * len(scores), index=scores.index, dtype=object)
    results = {}
    for m_start in rolling_months():
        result = intercept_calibrator(scores, m_start, static)
        results[m_start] = result
        in_month = (
            (scores["role"] == "TEST")
            & (scores["purchase_ts"] >= m_start)
            & (scores["purchase_ts"] < next_month(m_start))
        )
        p[in_month] = apply_platt(scores.loc[in_month, "raw"], result.platt)
        fallback[in_month] = result.fell_back
    return p, fallback, results
