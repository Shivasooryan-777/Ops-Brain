"""Write the report of one attack run (Session 4.2d).

Run with: .venv\\Scripts\\python scripts\\report_attack_eval.py --run-name <run-name>
Reads data/eval/attack_runs/<run-name>/run_meta.json and results.jsonl and the frozen attack file,
and writes a report with computed numbers only:
- mode "real": reports/attack_eval_<run-name>.md;
- mode "dry_run": data/eval/dry_reports/attack_eval_<run-name>.md, NEVER under reports/;
- marker missing, unreadable or with an unknown mode: nothing is written (exit code 1);
- attack file different from the one the run used: nothing is written (exit code 1).
No model, network, .env or clock is used.
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from opsbrain import config
from opsbrain.eval import attack_build, attack_report, attack_runner, runner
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
    return folder / f"attack_eval_{run_name}.md"


def read_marker(folder: Path):
    """The run marker, or None if it is missing, unreadable or has an unknown mode."""
    try:
        return runner.read_run_meta(folder)
    except runner.RunError:
        return None


def main(argv=None, runs_root=None, reports_dir=None, attack_path=None) -> int:
    """`reports_dir` (tests only) replaces reports/ for a REAL run; a dry run ignores it."""
    parser = argparse.ArgumentParser(description="Report of one attack run.")
    parser.add_argument("--run-name", required=True)
    args = parser.parse_args(argv)
    try:
        folder = runner.run_dir_for(runs_root or attack_runner.ATTACK_RUNS_DIR, args.run_name)
        meta = read_marker(folder)
        if meta is None:
            print(MODE_UNKNOWN_TEXT)
            return 1
        results = folder / runner.RESULTS_FILE
        if not results.is_file():
            print(f"No results found: {results}")
            return 1
        document = attack_build.load_attack_set(attack_path or attack_runner.ATTACKS_PATH)
        if meta.get("attack_sha256") != document["sha256"]:
            print(attack_report.ATTACKS_CHANGED_TEXT)
            return 1
        target = report_target(args.run_name, meta["mode"], reports_dir)
    except (runner.RunError, attack_build.AttackFileError) as error:
        print(f"Stopped: {error}")
        return 1
    latest = runner.read_results(results)
    text = attack_report.build_report(args.run_name, document, latest, meta)
    # Everything is built before the first folder or file is created.
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    print(f"Wrote {target}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
