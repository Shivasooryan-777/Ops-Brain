"""Black Friday 2017 stress report: windows, per-window quality and policy numbers, daily table.

A window is a range of DECISION days (inclusive). All windows lie inside the TEST period, so Black
Friday was never seen in training.
"""

from datetime import date, timedelta

import numpy as np
import pandas as pd

from opsbrain import config
from opsbrain.model import metrics
from opsbrain.model import policies as pol
from opsbrain.model.summary import stage_counts
from opsbrain.store.db import attach_read_only, get_connection

DAILY_START = date(2017, 11, 15)
DAILY_END = date(2017, 12, 5)


def windows() -> list:
    """(name, first day, last day) for the three windows, in time order."""
    return [
        ("before (2017-11-01 to 2017-11-19)", *config.PRE_WINDOW),
        ("Black Friday window (2017-11-20 to 2017-11-30)", *config.BF_WINDOW),
        ("after (2017-12-01 to 2017-12-31)", *config.POST_WINDOW),
    ]


def windows_overlap() -> bool:
    """True if any two of the three windows share a day."""
    spans = sorted((first, last) for _, first, last in windows())
    return any(spans[i][1] >= spans[i + 1][0] for i in range(len(spans) - 1))


def day_mask(day_column: pd.Series, first: date, last: date) -> np.ndarray:
    """Boolean mask of the rows whose decision day is between first and last (inclusive)."""
    return ((day_column >= pd.Timestamp(first)) & (day_column <= pd.Timestamp(last))).to_numpy()


def window_of(day_value) -> str | None:
    """The window name of one decision day, or None if it is in no window."""
    stamp = pd.Timestamp(day_value).date()
    for name, first, last in windows():
        if first <= stamp <= last:
            return name
    return None


def busiest_purchase_days(silver_con, top: int = 2) -> list:
    """(date, orders) of the busiest purchase days, from the silver orders table (all orders)."""
    rows = silver_con.execute(
        "SELECT CAST(order_purchase_timestamp AS DATE) AS d, COUNT(*) AS n FROM orders "
        "GROUP BY d ORDER BY n DESC, d ASC LIMIT ?",
        [top],
    ).fetchall()
    return [(r[0], int(r[1])) for r in rows]


# ---------------------------------------------------------------- per-window numbers


def _median(series: pd.Series):
    clean = series.dropna()
    return float(clean.median()) if len(clean) else float("nan")


def window_row(t, flags_p1, flags_p2, mask, fa, ml, rescue) -> dict:
    """Quality and policy numbers for the rows selected by `mask` (a boolean array)."""
    sub = t[mask]
    row = {"orders": len(sub), "days": int(sub["day"].nunique())}
    if len(sub) == 0:
        return row
    y, p = sub["is_late"], sub["p"]
    row.update({
        "late_rate": float(y.mean()), "mean_pred": float(p.mean()),
        "gap": float(p.mean() - y.mean()), "auc": metrics.auc(y, p), "brier": metrics.brier(y, p),
        "median_promised_days": _median(sub["promised_days"]),
        "median_handover_delay_days": _median(sub["handover_delay_days"]),
        "median_remaining_days": _median(sub["remaining_days_to_promise"]),
    })  # fmt: skip
    for key, flags in (("P2", flags_p2), ("P1", flags_p1)):
        tally = pol.day_tally(sub, np.asarray(flags)[mask])
        s = pol.totals(tally)
        head = pol.headline_row(s, fa, ml, rescue)
        _point, low, high = pol.day_block_bootstrap(
            tally, pol.stat_saving_per_order(fa, ml, rescue)
        )
        row[key] = {**head, "saving_low": low, "saving_high": high}
    return row


def window_table(t, flags_p1, flags_p2, fa, ml, rescue) -> list:
    """One entry per window, plus the Black Friday day itself."""
    entries = []
    for name, first, last in windows():
        mask = day_mask(t["day"], first, last)
        entries.append({"name": name, **window_row(t, flags_p1, flags_p2, mask, fa, ml, rescue)})
    bf = config.BLACK_FRIDAY_DATE
    mask = day_mask(t["day"], bf, bf)
    entries.append({"name": f"Black Friday day ({bf})",
                    **window_row(t, flags_p1, flags_p2, mask, fa, ml, rescue)})  # fmt: skip
    return entries


def daily_table(t, flags_p2) -> list:
    """One row for EVERY day from 2017-11-15 to 2017-12-05 (days without orders show 0 orders)."""
    frame = pd.DataFrame({
        "day": t["day"], "late": t["is_late"], "p": t["p"], "flag": np.asarray(flags_p2),
    })  # fmt: skip
    frame["tp"] = (frame["flag"] & (frame["late"] == 1)).astype(int)
    grouped = frame.groupby("day").agg(
        orders=("late", "size"), late=("late", "mean"), mean_pred=("p", "mean"),
        flagged=("flag", "sum"), tp=("tp", "sum"),
    )  # fmt: skip
    rows, day = [], DAILY_START
    while day <= DAILY_END:
        stamp = pd.Timestamp(day)
        if stamp in grouped.index:
            g = grouped.loc[stamp]
            flagged = int(g["flagged"])
            rows.append({
                "day": day, "orders": int(g["orders"]), "late_rate": float(g["late"]),
                "mean_pred": float(g["mean_pred"]), "flagged": flagged,
                "precision": (float(g["tp"]) / flagged) if flagged else float("nan"),
            })  # fmt: skip
        else:
            rows.append({"day": day, "orders": 0, "late_rate": float("nan"),
                         "mean_pred": float("nan"), "flagged": 0, "precision": float("nan")})  # fmt: skip
        day += timedelta(days=1)
    return rows


def stage_snapshot() -> dict:
    """Orders by stage at DEMO_NOW (the 2.2 stage function): the operational load snapshot."""
    con = get_connection(config.OLIST_FEATURES_DB, read_only=True)
    try:
        attach_read_only(con, config.OLIST_SILVER_DB, "silver")
        return stage_counts(con, config.DEMO_NOW)
    finally:
        con.close()
