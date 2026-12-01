"""Compare a free-form text-to-SQL run with a typed-tools golden run (Session 4.3b).

Run with:
    .venv\\Scripts\\python scripts\\report_tools_vs_sql.py --sql-run NAME --tools-run NAME
Reads data/eval/sql_runs/<sql-run>/ and data/eval/runs/<tools-run>/ (run_meta.json and
results.jsonl of each) and the frozen golden file. Writes reports/tools_vs_sql_<sql>_vs_<tools>.md
with computed numbers only. Nothing is written, and the exit code is 1, if: either run is a dry run
or has no marker; the golden hashes differ from each other or from the current golden file; the
models or hosts differ; the SQL run's protocol version or prompt hash is missing.
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from opsbrain.eval.scoring import GoldenFileError, load_golden
from opsbrain.experiments import sql_experiment as se
from opsbrain.experiments import tools_vs_sql_report as report


def _meta_or_none(folder):
    try:
        return se.read_run_meta(folder)
    except se.SqlRunError:
        return None  # unreadable, not an object, or an unknown mode


def main(argv=None, sql_root=None, tools_root=None, reports_dir=None, golden_path=None) -> int:
    """Tests pass their own folders (inside the project) and reports_dir; the owner passes none."""
    parser = argparse.ArgumentParser(description="Typed tools vs free-form SQL report.")
    parser.add_argument("--sql-run", required=True)
    parser.add_argument("--tools-run", required=True)
    args = parser.parse_args(argv)
    try:
        sql_folder = se.run_dir_for(sql_root or se.SQL_RUNS_DIR, args.sql_run)
        tools_folder = se.run_dir_for(tools_root or report.TOOLS_RUNS_DIR, args.tools_run)
        document = load_golden(golden_path or se.GOLDEN_PATH)
        sql_meta, tools_meta = _meta_or_none(sql_folder), _meta_or_none(tools_folder)
        report.check_pair(sql_meta, tools_meta, document)
        for folder in (sql_folder, tools_folder):
            if not (folder / se.RESULTS_FILE).is_file():
                print(f"Stopped: no results found in {folder.name}.")
                return 1
        text = report.build_comparison(
            args.sql_run, args.tools_run, sql_meta, tools_meta, document,
            se.read_results(sql_folder / se.RESULTS_FILE),
            se.read_results(tools_folder / se.RESULTS_FILE),
        )  # fmt: skip
        target = se.report_target(f"tools_vs_sql_{args.sql_run}_vs_{args.tools_run}.md",
                                  se.MODE_REAL, reports_dir)  # fmt: skip
    except (report.ReportRefusal, se.SqlRunError, GoldenFileError) as error:
        print(f"Refused: {error}")
        return 1
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    print(f"Wrote {target}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
