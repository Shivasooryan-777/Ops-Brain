"""Run the naive baseline on frame_A and frame_B and write reports/olist_baseline.md.

Run with: .venv/Scripts/python scripts/run_baseline.py   (after scripts/build_features.py)
No model is trained. Reads the features database and silver (read-only on silver); the features
database is opened read-only too.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from opsbrain import config
from opsbrain.model import baseline
from opsbrain.store.db import attach_read_only, get_connection


def main() -> int:
    if not config.OLIST_FEATURES_DB.is_file():
        print("Features database is missing: run scripts/build_features.py first.")
        return 1
    con = get_connection(config.OLIST_FEATURES_DB, read_only=True)
    try:
        attach_read_only(con, config.OLIST_SILVER_DB, "silver")
        predictions = {c: baseline.load_predictions(con, c) for c in ("A", "B")}
    finally:
        con.close()
    results = {c: baseline.evaluate(df) for c, df in predictions.items()}
    common = baseline.common_test_results(predictions["A"], predictions["B"])
    text = baseline.build_baseline_report(results, common)
    report = config.REPORTS_DIR / "olist_baseline.md"
    report.parent.mkdir(parents=True, exist_ok=True)
    report.write_text(text, encoding="utf-8")
    print("Done. Report: reports/olist_baseline.md")
    return 0


if __name__ == "__main__":
    sys.exit(main())
