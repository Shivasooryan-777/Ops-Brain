"""Per-group (region, state) quality and flag-rate tables, with Wilson 95% intervals.

This is a READING AID, not a fairness proof. Real lateness differs by region (distance is a
legitimate input, business rule 6.9), so different flag rates are expected. The checks that matter
more are the calibration gap and the error rates. Nothing here proves the model is "fair".
"""

import math

import numpy as np
import pandas as pd

from opsbrain import config
from opsbrain.model import metrics

Z_95 = 1.959963984540054  # the 97.5th percentile of the standard normal distribution

# Reading-aid heuristic for the ratios to the all-region value.
NOTABLE_LOW = 0.8
NOTABLE_HIGH = 1.25
NOTABLE_MIN_ORDERS = 1000

# A state gets its own line when it has at least this many TEST orders.
STATE_MIN_ORDERS = 300
ALWAYS_SHOWN_STATE = "AL"  # the top late-rate category in training: always shown


def wilson_interval(successes: float, n: float, z: float = Z_95) -> tuple:
    """Wilson score interval for a proportion. (nan, nan) if n is 0."""
    if n <= 0:
        return float("nan"), float("nan")
    p = successes / n
    denominator = 1.0 + z * z / n
    centre = (p + z * z / (2.0 * n)) / denominator
    half = z * math.sqrt(p * (1.0 - p) / n + z * z / (4.0 * n * n)) / denominator
    return centre - half, centre + half


def is_notable(ratio, n_orders: int) -> bool:
    """True if the ratio is outside [0.8, 1.25] AND the group has at least 1,000 orders."""
    if ratio is None or (isinstance(ratio, float) and math.isnan(ratio)):
        return False
    outside = ratio < NOTABLE_LOW or ratio > NOTABLE_HIGH
    return bool(outside and n_orders >= NOTABLE_MIN_ORDERS)


def _rate(k, n):
    """A proportion with its Wilson interval: dict with rate, low, high, k and n."""
    low, high = wilson_interval(k, n)
    return {"k": int(k), "n": int(n), "rate": (k / n) if n > 0 else float("nan"),
            "low": low, "high": high}  # fmt: skip


def _ratio(value, overall):
    if overall is None or math.isnan(overall) or overall == 0 or math.isnan(value):
        return float("nan")
    return value / overall


def group_counts(y, p, flag2, flag1) -> dict:
    """All the numbers of one group from its rows (y late 0/1, p probability, flags booleans)."""
    y = np.asarray(y, dtype=int)
    flag2 = np.asarray(flag2, dtype=bool)
    flag1 = np.asarray(flag1, dtype=bool)
    n, late = len(y), int(y.sum())
    on_time = n - late
    tp2 = int((flag2 & (y == 1)).sum())
    fp2 = int(flag2.sum()) - tp2
    return {
        "n": n,
        "late_rate": _rate(late, n),
        "mean_pred": float(np.mean(p)) if n else float("nan"),
        "auc": metrics.auc(y, p) if n else None,
        "flag_rate": _rate(int(flag2.sum()), n),
        "precision": _rate(tp2, int(flag2.sum())),
        "recall": _rate(tp2, late),
        "false_alarm_rate": _rate(fp2, on_time),
        "p1_flagged": int(flag1.sum()),
        "p1_flagged_late": int((flag1 & (y == 1)).sum()),
    }


def group_table(t: pd.DataFrame, flag2, flag1, group_col: str, groups: list) -> dict:
    """The overall line plus one line per group. `t` needs is_late, p and the group column.

    Adds the calibration gap (mean predicted minus observed) and the ratios of flag rate, recall
    and false-alarm rate to the all-orders value, with the 'notable' reading-aid mark.
    """
    flag2, flag1 = np.asarray(flag2, dtype=bool), np.asarray(flag1, dtype=bool)
    overall = group_counts(t["is_late"], t["p"], flag2, flag1)
    overall["gap"] = overall["mean_pred"] - overall["late_rate"]["rate"]
    rows = []
    for group in groups:
        mask = (t[group_col] == group).to_numpy()
        row = group_counts(t.loc[mask, "is_late"], t.loc[mask, "p"], flag2[mask], flag1[mask])
        row["group"] = group
        row["gap"] = row["mean_pred"] - row["late_rate"]["rate"]
        for key in ("flag_rate", "recall", "false_alarm_rate"):
            row[f"{key}_ratio"] = _ratio(row[key]["rate"], overall[key]["rate"])
        row["notable"] = [
            key for key in ("flag_rate", "recall", "false_alarm_rate")
            if is_notable(row[f"{key}_ratio"], row["n"])
        ]  # fmt: skip
        rows.append(row)
    return {"overall": overall, "rows": rows}


def region_names() -> list:
    return list(config.BRAZIL_REGIONS)


def states_to_show(t: pd.DataFrame) -> list:
    """States with at least STATE_MIN_ORDERS rows, plus AL always; sorted by name."""
    counts = t["customer_state"].value_counts()
    states = {s for s, n in counts.items() if n >= STATE_MIN_ORDERS}
    if ALWAYS_SHOWN_STATE in counts.index:
        states.add(ALWAYS_SHOWN_STATE)
    return sorted(states)
