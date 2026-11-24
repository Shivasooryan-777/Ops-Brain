"""Write the blank 20-question human baseline sheet (Session 4.1).

Run with: .venv\\Scripts\\python scripts\\make_human_baseline_sheet.py
Writes docs/human_baseline/questions.csv: the lowest ids of each category by the fixed quota
(A 3, B 3, C 3, E 3, D 2, F 2, G 2, H 2). Columns: id, question_text, my_answer, minutes_taken,
method. It holds NO ground truth. Fill in a copy at data/eval/human/human_baseline_filled.csv,
then run scripts/score_human_baseline.py.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from opsbrain.eval import report, runner
from opsbrain.eval.scoring import GoldenFileError, load_golden


def main(sheet_path=None, golden_path=None) -> int:
    try:
        document = load_golden(golden_path or runner.GOLDEN_PATH)
    except GoldenFileError as error:
        print(f"Stopped: {error}")
        return 1
    path = report.write_human_sheet(Path(sheet_path or report.HUMAN_SHEET_PATH), document)
    print(f"Wrote {path} with {len(report.human_sheet_questions(document))} questions.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
