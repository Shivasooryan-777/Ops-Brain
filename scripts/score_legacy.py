"""Score the cleaned legacy data against the answer key and write reports/legacy_cleaning_score.md.

Exits with a non-zero status if any QUALITY BAR row is FAIL (the report is written first).
Usage:  .venv\\Scripts\\python scripts\\score_legacy.py
"""

import sys
from pathlib import Path

# Make "import opsbrain" work when the script is run directly.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from opsbrain import config
from opsbrain.legacy.scoring import render_report, score_legacy


def main() -> None:
    result = score_legacy(config.SILVER_LEGACY_DB, config.ANSWER_KEY_DIR)
    report = render_report(result)
    (config.REPORTS_DIR / "legacy_cleaning_score.md").write_text(report, encoding="utf-8")
    failed = [name for name, ok, _ in result["quality_bar"] if not ok]
    for name, ok, evidence in result["quality_bar"]:
        print(("PASS" if ok else "FAIL"), name, "-", evidence)
    if failed:
        raise SystemExit(f"{len(failed)} quality bar row(s) FAILED.")


if __name__ == "__main__":
    main()
