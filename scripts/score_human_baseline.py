"""Score the filled human baseline sheet (Session 4.1).

Run with: .venv\\Scripts\\python scripts\\score_human_baseline.py
Reads data/eval/human/human_baseline_filled.csv (a filled copy of
docs/human_baseline/questions.csv), scores my_answer with the same scorer as the model, and
writes reports/human_baseline.md plus data/eval/human/human_baseline_scored.json (read by the run
report for its comparison line). The two permission questions are scored by the answer text only
and reported separately. If the filled file is missing: a clear message and exit code 1.
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from opsbrain.eval import report, runner
from opsbrain.eval.scoring import GoldenFileError, load_golden


def main(filled_path=None, scored_path=None, report_path=None, golden_path=None) -> int:
    filled = Path(filled_path or report.HUMAN_FILLED_PATH)
    if not filled.is_file():
        print(f"The filled human sheet is missing: {filled}")
        print("Copy docs/human_baseline/questions.csv there and fill in my_answer, "
              "minutes_taken and method.")  # fmt: skip
        return 1
    try:
        document = load_golden(golden_path or runner.GOLDEN_PATH)
        summary = report.score_human(report.read_filled_sheet(filled), document)
    except (GoldenFileError, ValueError) as error:
        print(f"Stopped: {error}")
        return 1
    scored = Path(scored_path or report.HUMAN_SCORED_PATH)
    scored.parent.mkdir(parents=True, exist_ok=True)
    scored.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    target = Path(report_path or report.HUMAN_REPORT_PATH)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(report.human_report(summary), encoding="utf-8")
    print(f"Wrote {target} and {scored}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
