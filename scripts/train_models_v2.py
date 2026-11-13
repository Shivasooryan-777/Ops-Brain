"""Variant v2 (no network features): training, predictions, R1 diagnostics, R2, report, charts.

Run with: .venv/Scripts/python scripts/train_models_v2.py   (after train_models.py)
Reads olist_features.duckdb and olist_silver.duckdb READ-ONLY. Adds new files only:
data/models/*_v2.*, tables pred_A_v2 / pred_B_v2 in the predictions database,
reports/olist_model_report_v2.md and reports/figures/v2_*.png. v1 outputs are never modified.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from opsbrain import config
from opsbrain.model import (
    adoption,
    artifacts,
    calibrate,
    evaluate,
    evaluate_v2,
    predictions,
    recal_diagnostics,
    recal_intercept,
    report_v2,
    splits,
    train,
)
from opsbrain.store.db import get_connection

CHECKPOINTS = ("A", "B")
SCORE_COLUMNS = ["purchase_ts", "delivered_ts", "role", "is_late"]


def read_v1_predictions(cp: str):
    """The v1 prediction table (read-only): order_id, p_raw, p_static."""
    con = get_connection(config.OLIST_PREDICTIONS_DB, read_only=True)
    try:
        return con.execute(
            f"SELECT order_id, p_raw, p_static FROM pred_{cp} ORDER BY order_id"
        ).df()
    finally:
        con.close()


def run_checkpoint(cp: str) -> dict:
    df = splits.load_frame(cp)
    result = train.train_checkpoint(df, cp, variant="v2")
    artifacts.save_artifacts(result)
    loaded = artifacts.load_artifacts(cp, variant="v2")  # score with the SAVED model
    scored = artifacts.score_dataframe(df, loaded)
    scores = df[SCORE_COLUMNS].assign(raw=scored["raw_score"])

    p_roll, fb_roll, _ = calibrate.rolling_probabilities(scores, loaded.platt)
    p_r2, fb_r2, r2_months = recal_intercept.intercept_probabilities(scores, loaded.platt)
    pred = predictions.make_pred_frame_v2(df, scored, (p_roll, fb_roll), (p_r2, fb_r2))

    base, train_rate = evaluate.baseline_predictions(cp)
    v1 = read_v1_predictions(cp).rename(columns={"p_raw": "v1_raw", "p_static": "v1_static"})
    ev = (
        pred.rename(columns={"p_rolling_r2": "p_r2"})
        .merge(v1, on="order_id")
        .merge(base, on="order_id")
    )
    ev = ev.merge(df[["order_id", "seller_n_prior"]], on="order_id")

    overall = evaluate_v2.overall_v2(ev, train_rate)
    evaluate.check_sanity(cp, overall["v2_raw"]["roc_auc"])  # stop if a TEST AUC is above 0.90
    comparison = evaluate_v2.r2_vs_static(ev)

    # R1: the v1 raw score is the logit of the stored (clipped) p_raw; v2 uses its raw log-odds.
    v1_card = artifacts.load_artifacts(cp)
    v1_scores = df[SCORE_COLUMNS].assign(
        raw=recal_diagnostics.raw_from_probability(
            v1.set_index("order_id").loc[df["order_id"], "v1_raw"]
        )
    )
    r1 = {
        ("v1", cp): recal_diagnostics.monthly_diagnostics(v1_scores, v1_card.platt),
        ("v2", cp): recal_diagnostics.monthly_diagnostics(scores, loaded.platt),
    }
    return {
        "df": df, "ev": ev, "pred": pred, "train_rate": train_rate, "r1": r1,
        "report": {
            "overall": overall,
            "role_aucs": evaluate_v2.role_aucs(ev),
            "trees_v1": v1_card.card["n_trees"],
            "trees_v2": result.best_iteration,
            "months_table": evaluate_v2.per_month_v2(ev),
            "buckets": evaluate_v2.buckets_v2(ev),
            "top_features": train.top_features_by_gain(result.booster, result.best_iteration),
        },
        "r2": {"months": {f"{m:%Y-%m}": r._asdict() for m, r in r2_months.items()},
               "comparison": comparison},
    }  # fmt: skip


def main() -> int:
    needed = (config.OLIST_FEATURES_DB, config.OLIST_SILVER_DB, config.OLIST_PREDICTIONS_DB)
    for path in needed:
        if not path.is_file():
            print(f"Missing {path.name}: run the earlier scripts first (train_models.py).")
            return 1
    try:
        done = {cp: run_checkpoint(cp) for cp in CHECKPOINTS}
    except evaluate.LeakageSuspected as error:
        print(f"STOP: {error}. Look for leakage; do not tune.")
        return 2
    predictions.write_v2_prediction_tables({cp: done[cp]["pred"] for cp in CHECKPOINTS})

    month_rows = {cp: done[cp]["report"]["months_table"] for cp in CHECKPOINTS}
    charts = report_v2.save_charts({cp: done[cp]["ev"] for cp in CHECKPOINTS}, month_rows)
    verdict = adoption.adoption_verdict(
        {cp: evaluate_v2.adoption_inputs(done[cp]["r2"]["comparison"]) for cp in CHECKPOINTS}
    )
    r1 = {}
    for cp in CHECKPOINTS:
        r1.update(done[cp]["r1"])
    data = {
        "A": done["A"]["report"], "B": done["B"]["report"],
        "common": evaluate.common_comparison(done["A"]["ev"].assign(p_raw=done["A"]["ev"]["p_raw"]),
                                             done["B"]["ev"], done["A"]["train_rate"],
                                             done["B"]["train_rate"]),
        "r1": r1,
        "r2": {"A": done["A"]["r2"], "B": done["B"]["r2"], "verdict": verdict},
        "charts": [p.name for p in charts],
    }  # fmt: skip
    out = config.REPORTS_DIR / "olist_model_report_v2.md"
    out.write_text(report_v2.build_v2_report(data), encoding="utf-8")
    for cp in CHECKPOINTS:
        r = done[cp]["report"]
        print(f"Checkpoint {cp}: v2 trees {r['trees_v2']}, TEST AUC "
              f"{r['overall']['v2_raw']['roc_auc']:.4f} (v1 {r['overall']['v1_raw']['roc_auc']:.4f})")  # fmt: skip
    print(f"R2 adopted: {verdict['adopt']}")
    print("Done. Report: reports/olist_model_report_v2.md")
    return 0


if __name__ == "__main__":
    sys.exit(main())
