"""Write the report of one golden run (Session 4.1, run modes added in Session 4.1b).

Run with: .venv\\Scripts\\python scripts\\report_golden_eval.py --run-name <run-name>
Reads data/eval/runs/<run-name>/run_meta.json, results.jsonl and the frozen golden file, and
writes a report with computed numbers only:
- mode "real": reports/golden_eval_<run-name>.md (the first line after the title names the
  model, the host and the golden sha256);
- mode "dry_run": data/eval/dry_reports/golden_eval_<run-name>.md, NEVER under reports/ (the
  first line after the title warns that a scripted fake model produced the numbers);
- marker missing, unreadable or with an unknown mode: nothing is written (exit code 1).
If the human baseline has been scored (scripts/score_human_baseline.py), the report adds one
comparison line.
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from opsbrain import config
from opsbrain.eval import report, runner
from opsbrain.eval.scoring import GoldenFileError, load_golden
from opsbrain.store.db import _is_inside

DRY_REPORTS_DIR = runner.EVAL_DIR / "dry_reports"
MODE_UNKNOWN_TEXT = "run mode unknown; cannot write a report"


def report_target(run_name: str, mode: str, reports_dir=None) -> Path:
    """Where the report goes. A dry-run report is never placed under reports/."""
    if mode == runner.MODE_DRY:
        folder = DRY_REPORTS_DIR.resolve()
        if _is_inside(folder, config.REPORTS_DIR.resolve()):
            raise runner.RunError("A dry-run report is never written under reports/.")
    else:
        folder = Path(reports_dir or config.REPORTS_DIR)
    return folder / f"golden_eval_{run_name}.md"


def main(argv=None, runs_root=None, reports_dir=None, golden_path=None, human_path=None) -> int:
    """`reports_dir` (tests only) replaces reports/ for a REAL run; a dry run ignores it."""
    parser = argparse.ArgumentParser(description="Report of one golden run.")
    parser.add_argument("--run-name", required=True)
    args = parser.parse_args(argv)
    try:
        folder = runner.run_dir_for(runs_root or runner.RUNS_DIR, args.run_name)
        try:
            meta = runner.read_run_meta(folder)
        except runner.RunError:
            meta = None  # unreadable, not an object, or an unknown mode
        if meta is None:
            print(MODE_UNKNOWN_TEXT)
            return 1
        results = folder / runner.RESULTS_FILE
        if not results.is_file():
            print(f"No results found: {results}")
            return 1
        document = load_golden(golden_path or runner.GOLDEN_PATH)
        report.check_golden_hash(meta, document)
        target = report_target(args.run_name, meta["mode"], reports_dir)
    except (runner.RunError, GoldenFileError) as error:
        if str(error) == report.GOLDEN_CHANGED_TEXT:
            print(report.GOLDEN_CHANGED_TEXT)
        else:
            print(f"Stopped: {error}")
        return 1
    latest = runner.read_results(results)
    human = report.load_human_summary(human_path or report.HUMAN_SCORED_PATH)
    text = report.build_report(args.run_name, document, latest, human, meta)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    print(f"Wrote {target}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
