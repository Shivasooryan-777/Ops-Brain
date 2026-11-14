"""Decision policies, the cost formula, daily tallies and the day-block bootstrap.

A "table" is a pandas DataFrame with the columns order_id, checkpoint_ts and is_late (0 or 1),
plus one probability (or score) column. The DECISION DAY of a row is the calendar date of its
checkpoint time (purchase date at checkpoint A, carrier hand-over date at checkpoint B).

Policies (business rule 6.6: a team can handle only N flags per day):
  P1  THRESHOLD       flag if p >= p*, where p* = false_alarm_cost / (false_alarm_cost + missed_late_cost)
  P2  TOP-N PER DAY   each day flag the N highest-risk orders (all of them if fewer than N)
  P3  THRESHOLD + CAP each day flag the top N among the orders with p >= p*
Ties in a ranking are broken by order_id ascending.
References: FLAG_NONE, FLAG_ALL, RANDOM at the same daily volume (expected values, no random
numbers) and the same rules applied to the naive baseline probabilities.
"""

import numpy as np
import pandas as pd

from opsbrain import config

TALLY_COLUMNS = ["n", "late", "flagged", "tp"]


# ---------------------------------------------------------------- the decision day


def add_decision_day(table: pd.DataFrame) -> pd.DataFrame:
    """A copy of the table with a `day` column (the calendar date of checkpoint_ts)."""
    out = table.reset_index(drop=True).copy()
    out["day"] = pd.to_datetime(out["checkpoint_ts"]).dt.normalize()
    return out


# ---------------------------------------------------------------- who gets flagged


def flag_threshold(scores, pstar: float) -> np.ndarray:
    """P1: flag every row whose probability is at least p*."""
    return np.asarray(scores, dtype=float) >= pstar


def flag_top_n_per_day(table: pd.DataFrame, scores, n: int, eligible=None) -> np.ndarray:
    """P2: each decision day, flag the n highest scores (ties: smaller order_id first).

    `table` needs the columns order_id and day (see add_decision_day). If `eligible` (a boolean
    array) is given, only those rows can be flagged. Returns a boolean array in table order.
    """
    if n <= 0:
        raise ValueError("n must be positive")
    frame = pd.DataFrame(
        {
            "day": table["day"].to_numpy(),
            "score": np.asarray(scores, dtype=float),
            "order_id": table["order_id"].to_numpy(),
        }
    )
    if eligible is not None:
        frame = frame[np.asarray(eligible, dtype=bool)]
    frame = frame.sort_values(["day", "score", "order_id"], ascending=[True, False, True])
    rank = frame.groupby("day").cumcount().to_numpy()
    flags = np.zeros(len(table), dtype=bool)
    flags[frame.index.to_numpy()[rank < n]] = True
    return flags


def flag_threshold_with_cap(table: pd.DataFrame, scores, pstar: float, n: int) -> np.ndarray:
    """P3: each day flag the top n among the rows with p >= p*."""
    return flag_top_n_per_day(table, scores, n, eligible=flag_threshold(scores, pstar))


def policy_flags(table, scores, policy: str, pstar: float, n: int) -> np.ndarray:
    """Flags for 'P1', 'P2' or 'P3' (the table must have the `day` column)."""
    if policy == "P1":
        return flag_threshold(scores, pstar)
    if policy == "P2":
        return flag_top_n_per_day(table, scores, n)
    if policy == "P3":
        return flag_threshold_with_cap(table, scores, pstar, n)
    raise ValueError(f"Unknown policy: {policy!r}")


# ---------------------------------------------------------------- daily tallies


def day_tally(table: pd.DataFrame, flags) -> pd.DataFrame:
    """One row per decision day: n orders, late orders, flagged orders, flagged AND late (tp)."""
    late = table["is_late"].to_numpy(dtype=int)
    flagged = np.asarray(flags, dtype=bool)
    frame = pd.DataFrame(
        {
            "day": table["day"].to_numpy(),
            "n": 1,
            "late": late,
            "flagged": flagged.astype(int),
            "tp": (flagged & (late == 1)).astype(int),
        }
    )
    return frame.groupby("day")[TALLY_COLUMNS].sum().astype(float)


def tally_flag_none(base: pd.DataFrame) -> pd.DataFrame:
    """FLAG_NONE from any tally of the same table (same n and late per day)."""
    out = base[TALLY_COLUMNS].copy()
    out["flagged"] = 0.0
    out["tp"] = 0.0
    return out


def tally_flag_all(base: pd.DataFrame) -> pd.DataFrame:
    """FLAG_ALL: every order is flagged, so every late order is a true positive."""
    out = base[TALLY_COLUMNS].copy()
    out["flagged"] = out["n"]
    out["tp"] = out["late"]
    return out


def tally_random_same_volume(policy_tally: pd.DataFrame) -> pd.DataFrame:
    """RANDOM at the same daily volume: expected true positives = flagged x the day's late share.

    No random numbers are used: this is the exact expected value, so the numbers can be fractions.
    """
    out = policy_tally[TALLY_COLUMNS].copy()
    out["tp"] = out["flagged"] * out["late"] / out["n"]
    return out


# ---------------------------------------------------------------- totals, cost, saving


def totals(tally: pd.DataFrame) -> dict:
    """Sums over days: n, late, flagged, tp, plus fp, fn, tn and the number of days."""
    s = {c: float(tally[c].sum()) for c in TALLY_COLUMNS}
    s["fp"] = s["flagged"] - s["tp"]
    s["fn"] = s["late"] - s["tp"]
    s["tn"] = s["n"] - s["late"] - s["fp"]
    s["days"] = float(len(tally))
    return s


def policy_cost(tp, fp, fn, false_alarm_cost: float, missed_late_cost: float, rescue_rate: float):
    """Cost = false_alarm_cost x FP + missed_late_cost x (FN + (1 - rescue_rate) x TP).

    A flagged late order (TP) costs nothing when rescue_rate is 1 (the upper bound); a missed late
    order (FN) costs the full missed_late_cost. Works on numbers and on numpy arrays.
    """
    return false_alarm_cost * fp + missed_late_cost * (fn + (1.0 - rescue_rate) * tp)


def cost_of_totals(t: dict, fa: float, ml: float, rescue: float) -> float:
    return policy_cost(t["tp"], t["fp"], t["fn"], fa, ml, rescue)


def cost_flag_none(late, ml: float):
    """FLAG_NONE: every late order is missed."""
    return ml * late


def _safe_ratio(top, bottom):
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where(np.asarray(bottom) > 0, np.asarray(top) / np.asarray(bottom), np.nan)


def headline_row(t: dict, fa: float, ml: float, rescue: float) -> dict:
    """The headline numbers of a policy from its totals (t comes from `totals`)."""
    cost = cost_of_totals(t, fa, ml, rescue)
    saving = cost_flag_none(t["late"], ml) - cost
    on_time = t["n"] - t["late"]
    return {
        "flags_per_day": t["flagged"] / t["days"],
        "share_flagged": t["flagged"] / t["n"],
        "precision": float(_safe_ratio(t["tp"], t["flagged"])),
        "recall": float(_safe_ratio(t["tp"], t["late"])),
        "false_alarm_rate": float(_safe_ratio(t["fp"], on_time)),
        "cost_per_order": cost / t["n"],
        "saving_per_order": saving / t["n"],
    }


# ---------------------------------------------------------------- sensitivity grid


def sensitivity_grid(false_alarm_cost: float, missed_late_cost: float, multipliers) -> list:
    """Every pair of (false alarm multiplier, missed late multiplier): 3 x 3 = 9 combinations."""
    return [
        {"fa_mult": fm, "ml_mult": mm, "fa": false_alarm_cost * fm, "ml": missed_late_cost * mm}
        for fm in multipliers
        for mm in multipliers
    ]


# ---------------------------------------------------------------- day-block bootstrap


def day_block_bootstrap(tally: pd.DataFrame, stat, reps=None, seed=None) -> tuple:
    """95% interval by resampling whole DAYS with replacement.

    `stat` takes a dict of summed tally columns (n, late, flagged, tp as numpy arrays, one value
    per resample) and returns one value per resample. Returns (point, low, high), where point is
    the statistic on the real data and low/high are the 2.5th and 97.5th percentiles. With the
    same seed the result is always the same. Needs at least 2 days.
    """
    reps = config.BOOTSTRAP_REPS if reps is None else reps
    seed = config.BOOTSTRAP_SEED if seed is None else seed
    values = tally[TALLY_COLUMNS].to_numpy(dtype=float)
    days = len(values)
    point_sums = {c: values[:, i].sum() for i, c in enumerate(TALLY_COLUMNS)}
    with np.errstate(divide="ignore", invalid="ignore"):
        point = float(stat(point_sums))
        if days < 2:
            return point, float("nan"), float("nan")
        rng = np.random.default_rng(seed)
        picks = rng.integers(0, days, size=(reps, days))
        sums = values[picks].sum(axis=1)
        draws = np.asarray(stat({c: sums[:, i] for i, c in enumerate(TALLY_COLUMNS)}), dtype=float)
    low, high = np.nanpercentile(draws, [2.5, 97.5])
    return point, float(low), float(high)


def stat_precision(s):
    return s["tp"] / s["flagged"]


def stat_recall(s):
    return s["tp"] / s["late"]


def stat_saving_per_order(fa: float, ml: float, rescue: float):
    """A saving-per-order statistic for the bootstrap (policy cost versus FLAG_NONE)."""

    def stat(s):
        fp = s["flagged"] - s["tp"]
        fn = s["late"] - s["tp"]
        cost = policy_cost(s["tp"], fp, fn, fa, ml, rescue)
        return (cost_flag_none(s["late"], ml) - cost) / s["n"]

    return stat


def stat_cost_per_order(fa: float, ml: float, rescue: float):
    def stat(s):
        fp = s["flagged"] - s["tp"]
        fn = s["late"] - s["tp"]
        return policy_cost(s["tp"], fp, fn, fa, ml, rescue) / s["n"]

    return stat
