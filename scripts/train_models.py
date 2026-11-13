"""Train the LightGBM models for checkpoints A and B and write every output.

Run with: .venv/Scripts/python scripts/train_models.py   (after build_features.py)
Reads olist_features.duckdb and olist_silver.duckdb READ-ONLY. Writes data/models/,
data/silver/olist_predictions.duckdb, reports/olist_model_report.md and reports/figures/*.png.
No TEST or NEITHER row is used for any fitting or decision (except the rolling-calibration
experiment, which uses only labels delivered before each month starts).
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from opsbrain import config
from opsbrain.model import (
    artifacts,
    calibrate,
    evaluate,
    predictions,
    report,
    splits,
    summary,
    train,
)

CHECKPOINTS = ("A", "B")


def run_checkpoint(cp: str) -> dict:
    """Train, save, reload, score and evaluate one checkpoint. Returns everything the report needs."""
    df = splits.load_frame(cp)
    result = train.train_checkpoint(df, cp)
    artifacts.save_artifacts(result)
    loaded = artifacts.load_artifacts(cp)  # score with the SAVED model, proving the round trip
    scored = artifacts.score_dataframe(df, loaded)

    scores = df[["purchase_ts", "delivered_ts", "role", "is_late"]].assign(raw=scored["raw_score"])
    p_rolling, fallback, months = calibrate.rolling_probabilities(scores, loaded.platt)
    pred = predictions.make_pred_frame(df, scored, p_rolling, fallback)

    base, train_rate = evaluate.baseline_predictions(cp)
    ev = pred.merge(base, on="order_id").merge(df[["order_id", "seller_n_prior"]], on="order_id")
    reference = summary.read_candidate_row(
        config.REPORTS_DIR / "olist_split_candidates.md", config.FIT_CUT.strftime("%Y-%m-%d")
    )
    counts = splits.role_counts(df)
    overall = evaluate.overall(ev, train_rate)
    evaluate.check_sanity(cp, overall["raw"]["roc_auc"])  # stop if a TEST AUC is above 0.90
    return {
        "df": df, "ev": ev, "pred": pred, "train_rate": train_rate,
        "roles": {"counts": counts, "reference": reference, "train_rows": int((df["split"] == "TRAIN").sum())},
        "report": {
            "train": {"trees": result.best_iteration, "intercept": result.platt.intercept,
                      "slope": result.platt.slope},
            "overall": overall,
            "rolling": evaluate.rolling_vs_static(ev),
            "months": {f"{m:%Y-%m}": r._asdict() for m, r in months.items()},
            "fit": evaluate.by_role(ev, "FIT"),
            "valid": evaluate.by_role(ev, "VALID"),
            "months_table": evaluate.per_month(ev),
            "buckets": evaluate.by_history_bucket(ev),
            "top_features": train.top_features_by_gain(result.booster, result.best_iteration),
        },
    }  # fmt: skip


def main() -> int:
    for path in (config.OLIST_FEATURES_DB, config.OLIST_SILVER_DB):
        if not path.is_file():
            print(f"Missing {path.name}: run the earlier scripts first.")
            return 1
    try:
        done = {cp: run_checkpoint(cp) for cp in CHECKPOINTS}
    except evaluate.LeakageSuspected as error:
        print(f"STOP: {error}. Look for leakage; do not tune.")
        return 2
    predictions.write_prediction_tables({cp: done[cp]["pred"] for cp in CHECKPOINTS})
    charts = report.save_charts({cp: done[cp]["ev"] for cp in CHECKPOINTS})
    ids = evaluate.common_ids(done["A"]["ev"], done["B"]["ev"])
    data = {
        "roles": {cp: {**done[cp]["roles"]} for cp in CHECKPOINTS},
        "common": evaluate.common_comparison(done["A"]["ev"], done["B"]["ev"],
                                             done["A"]["train_rate"], done["B"]["train_rate"]),
        "left": evaluate.time_left(done["A"]["df"], done["B"]["df"], ids),
        "charts": [p.name for p in charts],
        "A": done["A"]["report"],
        "B": done["B"]["report"],
    }  # fmt: skip
    for cp in CHECKPOINTS:  # report.py wants the role counts under 'counts'
        data["roles"][cp] = done[cp]["roles"]
    text = report.build_model_report(data)
    out = config.REPORTS_DIR / "olist_model_report.md"
    out.write_text(text, encoding="utf-8")
    for cp in CHECKPOINTS:
        print(f"Checkpoint {cp}: trees {done[cp]['report']['train']['trees']}, "
              f"TEST AUC {done[cp]['report']['overall']['raw']['roc_auc']:.4f}")  # fmt: skip
    print("Done. Report: reports/olist_model_report.md")
    return 0


if __name__ == "__main__":
    sys.exit(main())
