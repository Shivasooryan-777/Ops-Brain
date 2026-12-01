"""Curveball 1 (schema change): run one variant, or write the results file.

Usage (one variant at a time, then the report once all four exist):
    .venv\\Scripts\\python scripts\\run_curveball_1.py --variant V0
        --confirm-output data\\tmp\\curveball1
    .venv\\Scripts\\python scripts\\run_curveball_1.py --report
        --confirm-output data\\tmp\\curveball1

--confirm-output must name data\\tmp\\curveball1 (the only folder this script writes to, apart
from the results file docs/curveballs/curveball_1_results.md). The script refuses to reuse an
existing variant folder: remove it by hand to run that variant again.
"""

import argparse
import os
import sys
from pathlib import Path

# Make "import opsbrain" work when the script is run directly.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from opsbrain import config
from opsbrain.curveballs import schema_change as sc


def parse_args(argv):
    parser = argparse.ArgumentParser(description="Curveball 1: schema change detection.")
    parser.add_argument("--variant", choices=sc.VARIANTS)
    parser.add_argument("--report", action="store_true", help="write the results file")
    parser.add_argument("--confirm-output", default=None, help=r"must be data\tmp\curveball1")
    return parser.parse_args(argv)


def output_confirmed(text) -> bool:
    """True only if the given folder is exactly data/tmp/curveball1 of this project."""
    if not text:
        return False
    path = Path(text)
    if not path.is_absolute():
        path = config.PROJECT_ROOT / path
    wanted = os.path.normcase(str(sc.OUTPUT_ROOT.resolve()))
    return os.path.normcase(str(path.resolve())) == wanted


def summary_lines(result: dict) -> list:
    """A short plain-text summary of one variant's result (the full numbers are in result.json)."""
    pipeline = result["pipeline"]
    lines = [
        f"Variant {result['variant']}: {result['description']}",
        f"  pipeline completed: {pipeline['completed']}",
    ]
    if not pipeline["completed"]:
        lines += [
            f"  error class: {pipeline['error_class']}",
            f"  error text: {pipeline['error_text']}",
            f"  message names the change: {pipeline['names_change']}",
        ]
    lines.append(f"  output database written: {pipeline['silver_written']}")
    check = result["mutation"]["cell_check"]
    lines.append(
        f"  mutation: header changes {check['header_changes']}, changed cells "
        f"{check['changed_cells']} (outside status column: {check['changed_cells_outside_status']})"
    )
    if result["table_counts"]:
        for name, count in result["table_counts"].items():
            lines.append(f"  {name}: {count} rows")
    if result["injected_rows"]:
        trace = result["injected_rows"]
        for name, count in trace["fates"].items():
            lines.append(f"  {sc.NEW_STATUS} fate {name}: {count}")
        lines.append(f"  quarantined as STATUS_UNMAPPED: {trace['quarantined_as_status_unmapped']}")
        lines.append(
            "  order line still in clean table via another row: "
            f"{trace['key_still_in_clean_table_via_another_row']}"
        )
    accounting = result["accounting"]
    if accounting["available"]:
        lines.append(f"  row accounting closes: {accounting['closes']}")
    else:
        lines.append(f"  row accounting: {accounting['text']}")
    if result["control"] is not None:
        lines.append(f"  control matches real silver: {result['control']['matches']}")
        lines.append(f"  differing measures: {result['control']['differences']}")
    lines.append(f"  originals unchanged: {result['originals_unchanged']}")
    lines.append(f"VERDICT {result['variant']}: {result['verdict']}")
    return lines


def main(argv=None) -> int:
    args = parse_args(argv)
    if not output_confirmed(args.confirm_output):
        print(r"REFUSED: pass --confirm-output data\tmp\curveball1 (the only output folder).")
        return 2
    if args.report == bool(args.variant):
        print("REFUSED: give exactly one of --variant or --report.")
        return 2
    if args.report:
        try:
            path = sc.write_results_markdown()
        except FileNotFoundError as error:
            print(f"REFUSED: {error}")
            return 2
        print(f"Results file written: {path.relative_to(config.PROJECT_ROOT).as_posix()}")
        return 0
    try:
        result = sc.run_variant(args.variant)
    except FileExistsError as error:
        print(f"REFUSED: {error}")
        return 2
    print("\n".join(summary_lines(result)))
    folder = (sc.OUTPUT_ROOT / args.variant).relative_to(config.PROJECT_ROOT).as_posix()
    print(f"Result file: {folder}/{sc.RESULT_FILE_NAME}")
    if result["verdict"] == sc.CONTROL_BROKEN:
        print("STOP: the control run did not match the real values.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
