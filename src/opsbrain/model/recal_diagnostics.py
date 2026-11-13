"""Rolling diagnostics R1: why the full-Platt rolling recalibration of Session 2.3 did badly.

For every rolling month (2017-12 to 2018-08) the full Platt calibrator is fitted with exactly the
2.3 window rule, and we report its numbers. A slope that is zero or negative would REVERSE the
ranking of the orders inside that month (flag SLOPE_NOT_POSITIVE).
"""

import numpy as np
import pandas as pd

from opsbrain.model import metrics
from opsbrain.model.calibrate import (
    Platt,
    apply_platt,
    next_month,
    rolling_calibrator,
    rolling_months,
)
from opsbrain.model.recal_intercept import window_rows

FLAG = "SLOPE_NOT_POSITIVE"


def raw_from_probability(p_raw) -> np.ndarray:
    """Log-odds of a probability clipped to [0.001, 0.999].

    Used for the v1 models, whose raw scores are taken from the stored p_raw column. (For these
    models the raw log-odds lie well inside the clip range, so nothing is cut.)
    """
    return metrics.logit(np.asarray(p_raw, dtype=float))


def monthly_diagnostics(scores: pd.DataFrame, static: Platt) -> list:
    """One dict per rolling month. `scores` needs raw, is_late, delivered_ts, purchase_ts, role."""
    rows = []
    for m_start in rolling_months():
        result = rolling_calibrator(scores, m_start, static)
        window = window_rows(scores, m_start)
        month = scores[
            (scores["role"] == "TEST")
            & (scores["purchase_ts"] >= m_start)
            & (scores["purchase_ts"] < next_month(m_start))
        ]
        calibrated = apply_platt(month["raw"], result.platt)
        rows.append({
            "month": f"{m_start:%Y-%m}",
            "window_rows": len(window),
            "window_positives": result.n_late,
            "window_late_rate": float(window["is_late"].mean()) if len(window) else None,
            "month_late_rate": float(month["is_late"].mean()) if len(month) else None,
            "intercept": result.platt.intercept,
            "slope": result.platt.slope,
            "fell_back": result.fell_back,
            "flag": FLAG if result.platt.slope <= 0 else "",
            "auc_raw": metrics.auc(month["is_late"], month["raw"]),
            "auc_rolling": metrics.auc(month["is_late"], calibrated),
        })  # fmt: skip
    return rows


def reversed_months(rows: list) -> list:
    """The months whose calibrator slope is zero or negative."""
    return [r["month"] for r in rows if r["flag"] == FLAG]
