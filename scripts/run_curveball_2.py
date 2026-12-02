"""Curveball 2: before/after snapshots of the code base and the footprint report (no git).

Usage (one mode per call):
    .venv\\Scripts\\python scripts\\run_curveball_2.py --snapshot-before
    .venv\\Scripts\\python scripts\\run_curveball_2.py --snapshot-after
    .venv\\Scripts\\python scripts\\run_curveball_2.py --report

Snapshots go to data/tmp/curveball2 (git-ignored) and are never replaced: to take one again,
the owner removes the old one by hand. The report writes docs/curveballs/curveball_2_results.md.
Exit codes: 0 ok, 1 refused (snapshot exists, snapshot missing, stored copy mismatch), 2 bad args.
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from opsbrain import config
from opsbrain.curveballs import change_footprint as fp


def parse_args(argv):
    parser = argparse.ArgumentParser(description="Curveball 2 change footprint.")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--snapshot-before", action="store_true")
    mode.add_argument("--snapshot-after", action="store_true")
    mode.add_argument("--report", action="store_true")
    return parser.parse_args(argv)


def run_report(out_dir: Path, allowed_root: Path, results_path: Path) -> int:
    before = fp.load_snapshot(out_dir, "before", allowed_root)
    after = fp.load_snapshot(out_dir, "after", allowed_root)
    result = fp.compare(before, after, fp.check_output_dir(out_dir, allowed_root))
    results_path.parent.mkdir(parents=True, exist_ok=True)
    results_path.write_text(fp.render_results(result), encoding="utf-8")
    print("\n".join(fp.total_lines(result)))
    print(f"Results written to {results_path.name}")
    return 0


def main(argv=None, scope_root=None, out_dir=None, allowed_root=None, results_path=None) -> int:
    """The last four arguments exist only so tests can point everything at a temporary folder."""
    args = parse_args(argv)
    scope_root = Path(scope_root or config.PROJECT_ROOT)
    allowed_root = Path(allowed_root or fp.OUTPUT_ROOT)
    out_dir = Path(out_dir or fp.OUTPUT_ROOT)
    results_path = Path(results_path or fp.RESULTS_PATH)
    try:
        if args.report:
            return run_report(out_dir, allowed_root, results_path)
        kind = "before" if args.snapshot_before else "after"
        count = fp.write_snapshot(scope_root, out_dir, kind, allowed_root)
        print(f"{kind} snapshot: {count} files written to {fp.MANIFEST_NAMES[kind]}")
        return 0
    except (FileExistsError, FileNotFoundError, fp.FootprintError, ValueError) as error:
        print(f"Refused: {error}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
