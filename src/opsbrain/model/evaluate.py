"""Evaluation tables (TEST rows unless stated). All numbers are computed here, by code.

`ev` is a DataFrame for one checkpoint with the columns: order_id, purchase_ts, role, is_late,
p_raw, p_static, p_rolling (NaN where not defined), p_base (naive baseline), seller_n_prior.
"""

import numpy as np
import pandas as pd

from opsbrain import config
from opsbrain.model import metrics
from opsbrain.model.baseline import load_predictions
from opsbrain.store.db import attach_read_only, get_connection

# Seller-history buckets (seller_n_prior). They partition every row.
BUCKETS = [("0 (new seller)", 0, 0), ("1-9", 1, 9), ("10-49", 10, 49), ("50+", 50, None)]

SANITY_AUC_LIMIT = 0.90


class LeakageSuspected(Exception):
    """A TEST AUC above 0.90 is too good to be true for this problem: stop and look for leakage."""


def metric_row(y, p) -> dict:
    return metrics.full_metrics(y, p, config.CALIBRATION_BINS)


def test_rows(ev: pd.DataFrame) -> pd.DataFrame:
    return ev[ev["role"] == "TEST"]


# ---------------------------------------------------------------- the baseline predictions


def baseline_predictions(checkpoint: str) -> tuple:
    """(DataFrame order_id -> p_base, TRAIN late rate) from the naive baseline (read-only)."""
    con = get_connection(config.OLIST_FEATURES_DB, read_only=True)
    try:
        attach_read_only(con, config.OLIST_SILVER_DB, "silver")
        preds = load_predictions(con, checkpoint)
    finally:
        con.close()
    out = preds[["order_id", "pred"]].rename(columns={"pred": "p_base"})
    return out, preds.attrs["train_rate"]


# ---------------------------------------------------------------- tables


def overall(ev: pd.DataFrame, train_rate: float) -> dict:
    """TEST metrics: baseline, constant TRAIN rate, model RAW, model STATIC-calibrated."""
    t = test_rows(ev)
    y = t["is_late"]
    return {
        "baseline": metric_row(y, t["p_base"]),
        "constant": metric_row(y, np.full(len(t), train_rate)),
        "raw": metric_row(y, t["p_raw"]),
        "static": metric_row(y, t["p_static"]),
    }


def rolling_vs_static(ev: pd.DataFrame) -> dict:
    """Static versus rolling calibration on the SAME rows (TEST rows from 2017-12 on)."""
    t = test_rows(ev)
    t = t[t["p_rolling"].notna()]
    y = t["is_late"]
    return {
        "n": len(t),
        "raw": metric_row(y, t["p_raw"]),
        "static": metric_row(y, t["p_static"]),
        "rolling": metric_row(y, t["p_rolling"]),
    }


def by_role(ev: pd.DataFrame, role: str) -> dict:
    """Raw and static metrics on the rows of one role (FIT or VALID)."""
    r = ev[ev["role"] == role]
    return {"raw": metric_row(r["is_late"], r["p_raw"]),
            "static": metric_row(r["is_late"], r["p_static"])}  # fmt: skip


def per_month(ev: pd.DataFrame) -> list:
    """One row per TEST purchase month; the n values add up to the TEST size."""
    t = test_rows(ev)
    rows = []
    for month, g in t.groupby(t["purchase_ts"].dt.strftime("%Y-%m")):
        rows.append({
            "month": month, "n": len(g), "observed": float(g["is_late"].mean()),
            "mean_raw": float(g["p_raw"].mean()), "mean_static": float(g["p_static"].mean()),
            "auc": metrics.auc(g["is_late"], g["p_raw"]),
            "brier_raw": metrics.brier(g["is_late"], g["p_raw"]),
            "brier_static": metrics.brier(g["is_late"], g["p_static"]),
        })  # fmt: skip
    return rows


def history_bucket(n_prior) -> str:
    for name, low, high in BUCKETS:
        if n_prior >= low and (high is None or n_prior <= high):
            return name
    raise ValueError(f"bad seller_n_prior: {n_prior}")


def by_history_bucket(ev: pd.DataFrame) -> list:
    """TEST rows split by seller_n_prior bucket (the buckets partition the TEST rows)."""
    t = test_rows(ev)
    bucket = t["seller_n_prior"].map(history_bucket)
    rows = []
    for name, _, _ in BUCKETS:
        g = t[bucket == name]
        rows.append({
            "bucket": name, "n": len(g),
            "observed": float(g["is_late"].mean()) if len(g) else None,
            "model_auc": metrics.auc(g["is_late"], g["p_raw"]) if len(g) else None,
            "base_auc": metrics.auc(g["is_late"], g["p_base"]) if len(g) else None,
            "model_brier": metrics.brier(g["is_late"], g["p_static"]) if len(g) else None,
            "base_brier": metrics.brier(g["is_late"], g["p_base"]) if len(g) else None,
        })  # fmt: skip
    return rows


# ---------------------------------------------------------------- A versus B on identical orders


def common_ids(ev_a: pd.DataFrame, ev_b: pd.DataFrame) -> set:
    """TEST order_ids present in BOTH checkpoints."""
    return set(test_rows(ev_a)["order_id"]) & set(test_rows(ev_b)["order_id"])


def common_comparison(ev_a, ev_b, train_rate_a, train_rate_b) -> dict:
    ids = common_ids(ev_a, ev_b)
    sub_a = ev_a[ev_a["order_id"].isin(ids) & (ev_a["role"] == "TEST")]
    sub_b = ev_b[ev_b["order_id"].isin(ids) & (ev_b["role"] == "TEST")]
    return {"n": len(ids), "A": overall(sub_a.assign(role="TEST"), train_rate_a),
            "B": overall(sub_b.assign(role="TEST"), train_rate_b)}  # fmt: skip


def time_left(frame_a: pd.DataFrame, frame_b: pd.DataFrame, ids: set) -> list:
    """Median, 25th and 75th percentile of the time-left features on the common test set."""
    a = frame_a[frame_a["order_id"].isin(ids) & (frame_a["role"] == "TEST")]
    b = frame_b[frame_b["order_id"].isin(ids) & (frame_b["role"] == "TEST")]
    rows = []
    for label, series in (
        ("promised_days (known at A)", a["promised_days"]),
        ("handover_delay_days (known at B)", b["handover_delay_days"]),
        ("remaining_days_to_promise (known at B)", b["remaining_days_to_promise"]),
    ):
        q25, q50, q75 = np.nanpercentile(series.astype(float), [25, 50, 75])
        rows.append({"feature": label, "p25": float(q25), "median": float(q50), "p75": float(q75),
                     "n": int(series.notna().sum())})  # fmt: skip
    return rows


def check_sanity(checkpoint: str, test_auc) -> None:
    """Stop if a TEST AUC is above 0.90 (do not tune: look for leakage)."""
    if test_auc is not None and test_auc > SANITY_AUC_LIMIT:
        raise LeakageSuspected(f"Checkpoint {checkpoint}: TEST AUC {test_auc:.4f} is above 0.90")
