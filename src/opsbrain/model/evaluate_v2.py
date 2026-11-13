"""Evaluation tables for variant v2 (same definitions as Session 2.3; TEST rows unless stated).

`ev` is a DataFrame for one checkpoint with the columns: order_id, purchase_ts, role, is_late,
v1_raw, v1_static (from the v1 prediction table), p_raw, p_static (v2), p_r2 (v2 intercept-only
rolling; NaN where undefined), p_base (naive baseline) and seller_n_prior.
"""

import numpy as np
import pandas as pd

from opsbrain.model import metrics
from opsbrain.model.evaluate import BUCKETS, history_bucket, metric_row, test_rows


def overall_v2(ev: pd.DataFrame, train_rate: float) -> dict:
    """TEST metrics: baseline, constant, v1 raw and static, v2 raw and static."""
    t = test_rows(ev)
    y = t["is_late"]
    return {
        "baseline": metric_row(y, t["p_base"]),
        "constant": metric_row(y, np.full(len(t), train_rate)),
        "v1_raw": metric_row(y, t["v1_raw"]),
        "v1_static": metric_row(y, t["v1_static"]),
        "v2_raw": metric_row(y, t["p_raw"]),
        "v2_static": metric_row(y, t["p_static"]),
    }


def r2_vs_static(ev: pd.DataFrame) -> dict:
    """v2 static versus v2 R2 on the SAME rows (TEST rows purchased from 2017-12 on)."""
    t = test_rows(ev)
    t = t[t["p_r2"].notna()]
    y = t["is_late"]
    return {
        "n": len(t),
        "raw": metric_row(y, t["p_raw"]),
        "static": metric_row(y, t["p_static"]),
        "r2": metric_row(y, t["p_r2"]),
    }


def adoption_inputs(comparison: dict) -> dict:
    """The three numbers per predictor that the adoption rule needs."""
    pick = lambda m: {"ece": m["ece"], "log_loss": m["log_loss"], "auc": m["roc_auc"]}
    return {"static": pick(comparison["static"]), "r2": pick(comparison["r2"])}


def _mean_or_none(series):
    clean = series.dropna()
    return float(clean.mean()) if len(clean) else None


def per_month_v2(ev: pd.DataFrame) -> list:
    """One row per TEST purchase month; n adds up to the TEST size."""
    t = test_rows(ev)
    rows = []
    for month, g in t.groupby(t["purchase_ts"].dt.strftime("%Y-%m")):
        y = g["is_late"]
        rows.append({
            "month": month, "n": len(g), "observed": float(y.mean()),
            "mean_raw": float(g["p_raw"].mean()), "mean_static": float(g["p_static"].mean()),
            "mean_r2": _mean_or_none(g["p_r2"]),
            "auc_v2": metrics.auc(y, g["p_raw"]), "auc_v1": metrics.auc(y, g["v1_raw"]),
            "auc_base": metrics.auc(y, g["p_base"]),
            "brier_raw": metrics.brier(y, g["p_raw"]),
            "brier_static": metrics.brier(y, g["p_static"]),
        })  # fmt: skip
    return rows


def buckets_v2(ev: pd.DataFrame) -> list:
    """TEST rows split by seller_n_prior bucket (the buckets partition the TEST rows)."""
    t = test_rows(ev)
    bucket = t["seller_n_prior"].map(history_bucket)
    rows = []
    for name, _, _ in BUCKETS:
        g = t[bucket == name]
        y = g["is_late"]
        rows.append({
            "bucket": name, "n": len(g),
            "observed": float(y.mean()) if len(g) else None,
            "auc_v2": metrics.auc(y, g["p_raw"]) if len(g) else None,
            "auc_v1": metrics.auc(y, g["v1_raw"]) if len(g) else None,
            "auc_base": metrics.auc(y, g["p_base"]) if len(g) else None,
            "brier_v2": metrics.brier(y, g["p_static"]) if len(g) else None,
        })  # fmt: skip
    return rows


def role_aucs(ev: pd.DataFrame) -> dict:
    """ROC AUC on FIT, VALID and TEST for v1 and v2 (FIT and VALID are in-sample)."""
    out = {}
    for role in ("FIT", "VALID", "TEST"):
        g = ev[ev["role"] == role]
        out[role] = {"v1": metrics.auc(g["is_late"], g["v1_raw"]),
                     "v2": metrics.auc(g["is_late"], g["p_raw"])}  # fmt: skip
    return out
