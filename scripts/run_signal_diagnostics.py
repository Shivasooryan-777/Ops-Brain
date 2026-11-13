"""Feature signal diagnostics (run BEFORE training). Writes reports/olist_feature_signal.md.

Run with: .venv/Scripts/python scripts/run_signal_diagnostics.py
Reads olist_features.duckdb and olist_silver.duckdb READ-ONLY. Fits nothing.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from opsbrain import config
from opsbrain.model import signal, splits


def main() -> int:
    if not config.OLIST_FEATURES_DB.is_file():
        print("Features database is missing: run scripts/build_features.py first.")
        return 1
    results = {c: signal.analyse(splits.load_frame(c), c) for c in ("A", "B")}
    report = config.REPORTS_DIR / "olist_feature_signal.md"
    report.parent.mkdir(parents=True, exist_ok=True)
    report.write_text(signal.build_signal_report(results), encoding="utf-8")
    print("Done. Report: reports/olist_feature_signal.md")
    return 0


if __name__ == "__main__":
    sys.exit(main())
