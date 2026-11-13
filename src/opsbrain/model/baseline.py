"""The naive baseline: no training, no fitted parameters.

Prediction for a row:
1. the seller's prior late rate (as of the checkpoint) if the seller has history;
2. otherwise the AS-OF global late rate: all history orders delivered strictly before the row's
   checkpoint time;
3. if that has zero orders, the TRAIN late rate (late rate of the TRAIN split), counted as a
   fallback.
"""

import math

import pandas as pd

from opsbrain.model import metrics
from opsbrain.model.features import build_history_tables
from opsbrain.olist.summary import md_table


def _fmt(value, digits: int = 4) -> str:
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return "n/a"
    return f"{value:.{digits}f}"


# ---------------------------------------------------------------- predictions


def load_predictions(con, checkpoint: str) -> pd.DataFrame:
    """Baseline predictions for every row of frame_<checkpoint>.

    `con` has silver attached as `silver` and the frames in the main database.
    Adds the columns: pred, source ('seller', 'global_asof' or 'train_rate').
    """
    build_history_tables(con)  # creates the temp table _net_cum (cumulative history, all sellers)
    df = con.execute(
        f"""
        SELECT f.order_id, f.checkpoint_ts, f.purchase_ts, f.split, f.is_late,
               f.seller_has_history, f.seller_prior_late_rate,
               CASE WHEN COALESCE(g.cum_n, 0) = 0 THEN NULL
                    ELSE CAST(g.cum_late AS DOUBLE) / g.cum_n END AS global_asof_rate
        FROM frame_{checkpoint} f
        ASOF LEFT JOIN _net_cum g ON f.checkpoint_ts > g.delivered_ts
        ORDER BY f.order_id
        """
    ).df()
    df["is_late"] = df["is_late"].astype(int)
    df["seller_has_history"] = df["seller_has_history"].astype(bool)
    train = df[df["split"] == "TRAIN"]
    if len(train) == 0:
        raise ValueError(
            f"frame_{checkpoint} has no TRAIN rows: cannot compute the TRAIN late rate"
        )
    train_rate = float(train["is_late"].mean())
    df["pred"] = train_rate
    df["source"] = "train_rate"
    has_global = df["global_asof_rate"].notna()
    df.loc[has_global, "pred"] = df.loc[has_global, "global_asof_rate"]
    df.loc[has_global, "source"] = "global_asof"
    seller = df["seller_has_history"]
    df.loc[seller, "pred"] = df.loc[seller, "seller_prior_late_rate"]
    df.loc[seller, "source"] = "seller"
    df.attrs["train_rate"] = train_rate
    return df


# ---------------------------------------------------------------- results


def _metrics_row(df: pd.DataFrame) -> dict:
    return metrics.all_metrics(df["is_late"], df["pred"])


def evaluate(df: pd.DataFrame) -> dict:
    """All baseline numbers for one checkpoint's predictions (TEST rows only are scored)."""
    train_rate = df.attrs["train_rate"]
    test = df[df["split"] == "TEST"]
    months = test["purchase_ts"].dt.strftime("%Y-%m")
    return {
        "train_rate": train_rate,
        "train_n": int((df["split"] == "TRAIN").sum()),
        "test_late_rate": float(test["is_late"].mean()) if len(test) else None,
        "overall": _metrics_row(test),
        "reference": metrics.constant_reference(test["is_late"], train_rate),
        "per_month": {m: _metrics_row(g) for m, g in test.groupby(months)},
        "with_history": _metrics_row(test[test["seller_has_history"]]),
        "no_history": _metrics_row(test[~test["seller_has_history"]]),
        "fallback_test": int((test["source"] == "train_rate").sum()),
        "fallback_all": int((df["source"] == "train_rate").sum()),
        "source_counts_test": test["source"].value_counts().to_dict(),
    }


def common_test_results(df_a: pd.DataFrame, df_b: pd.DataFrame) -> dict:
    """A and B scored on the TEST orders that are in BOTH frames."""
    test_a = df_a[df_a["split"] == "TEST"]
    test_b = df_b[df_b["split"] == "TEST"]
    ids = set(test_a["order_id"]) & set(test_b["order_id"])
    a = test_a[test_a["order_id"].isin(ids)]
    b = test_b[test_b["order_id"].isin(ids)]
    return {
        "n": len(ids),
        "A": _metrics_row(a),
        "B": _metrics_row(b),
        "A_ref": metrics.constant_reference(a["is_late"], df_a.attrs["train_rate"]),
        "B_ref": metrics.constant_reference(b["is_late"], df_b.attrs["train_rate"]),
    }


# ---------------------------------------------------------------- the report


METRIC_HEADERS = ["n", "late rate", "ROC AUC", "PR AUC", "Brier", "log loss"]


def _metric_cells(m: dict) -> list:
    return [
        m["n"],
        _fmt(m["late_rate"]),
        _fmt(m["roc_auc"]),
        _fmt(m["pr_auc"]),
        _fmt(m["brier"]),
        _fmt(m["log_loss"]),
    ]


def _overall_section(results: dict) -> str:
    rows = []
    for checkpoint in ("A", "B"):
        r = results[checkpoint]
        rows.append([f"{checkpoint} baseline", *_metric_cells(r["overall"])])
        ref = r["reference"]
        rows.append(
            [f"{checkpoint} constant TRAIN rate ({_fmt(ref['rate'])})", r["overall"]["n"],
             _fmt(r["overall"]["late_rate"]), "n/a", "n/a", _fmt(ref["brier"]),
             _fmt(ref["log_loss"])]
        )  # fmt: skip
    lines = ["## 1. Overall TEST metrics\n", md_table(["predictor", *METRIC_HEADERS], rows), ""]
    for checkpoint in ("A", "B"):
        r = results[checkpoint]
        lines.append(
            f"- Checkpoint {checkpoint}: TRAIN late rate {_fmt(r['train_rate'])} "
            f"({r['train_n']:,} TRAIN rows); TEST late rate {_fmt(r['test_late_rate'])}."
        )
    return "\n".join(lines) + "\n"


def _common_section(common: dict) -> str:
    rows = [
        ["A baseline", *_metric_cells(common["A"])],
        ["B baseline", *_metric_cells(common["B"])],
        ["A constant TRAIN rate", common["A"]["n"], _fmt(common["A"]["late_rate"]), "n/a", "n/a",
         _fmt(common["A_ref"]["brier"]), _fmt(common["A_ref"]["log_loss"])],
        ["B constant TRAIN rate", common["B"]["n"], _fmt(common["B"]["late_rate"]), "n/a", "n/a",
         _fmt(common["B_ref"]["brier"]), _fmt(common["B_ref"]["log_loss"])],
    ]  # fmt: skip
    return (
        "## 2. Common TEST set (orders in both frame_A and frame_B TEST)\n\n"
        f"{common['n']:,} orders. A and B are compared on identical orders.\n\n"
        + md_table(["predictor", *METRIC_HEADERS], rows)
        + "\n"
    )


def _month_section(results: dict) -> str:
    out = ["## 3. Per purchase month (TEST)\n"]
    for checkpoint in ("A", "B"):
        rows = [[m, *_metric_cells(v)] for m, v in sorted(results[checkpoint]["per_month"].items())]
        out.append(f"### Checkpoint {checkpoint}\n\n" + md_table(["month", *METRIC_HEADERS], rows))
        out.append("")
    return "\n".join(out)


def _history_section(results: dict) -> str:
    out = ["## 4. Sellers with history versus new sellers (TEST)\n"]
    rows = []
    for checkpoint in ("A", "B"):
        r = results[checkpoint]
        rows.append([f"{checkpoint}: seller has history", *_metric_cells(r["with_history"])])
        rows.append([f"{checkpoint}: new seller (no history)", *_metric_cells(r["no_history"])])
    out.append(md_table(["group", *METRIC_HEADERS], rows))
    return "\n".join(out) + "\n"


def _fallback_section(results: dict) -> str:
    rows = []
    for checkpoint in ("A", "B"):
        r = results[checkpoint]
        counts = r["source_counts_test"]
        rows.append([
            checkpoint, counts.get("seller", 0), counts.get("global_asof", 0),
            counts.get("train_rate", 0), r["fallback_all"],
        ])  # fmt: skip
    headers = ["checkpoint", "TEST rows: seller rate", "TEST rows: as-of global rate",
               "TEST rows: TRAIN-rate fallback", "all frame rows: TRAIN-rate fallback"]  # fmt: skip
    return "## 5. Which rule made each prediction\n\n" + md_table(headers, rows) + "\n"


def build_baseline_report(results: dict, common: dict) -> str:
    """The baseline report as text. `results` has keys 'A' and 'B' (from evaluate)."""
    intro = (
        "# Olist naive baseline\n\n"
        "Generated by code. Every number is computed from the data. Nothing is trained: the "
        "baseline has no fitted parameters.\n\n"
        "Prediction = the seller's prior late rate as of the checkpoint if the seller has history; "
        "otherwise the as-of global late rate (history orders delivered strictly before the "
        "checkpoint); if that has zero orders, the TRAIN late rate. "
        "Log loss clips probabilities to [0.001, 0.999]. Metrics are computed on the TEST split "
        "only. ROC AUC and PR AUC are 'n/a' where a group has only one class.\n"
    )
    parts = [
        intro,
        _overall_section(results),
        _common_section(common),
        _month_section(results),
        _history_section(results),
        _fallback_section(results),
    ]
    return "\n".join(parts)
