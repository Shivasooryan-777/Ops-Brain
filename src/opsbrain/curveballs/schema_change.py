"""Curveball 1 (schema change): the customer changes their export.

This module builds mutated COPIES of the legacy exports and runs the UNCHANGED cleaning pipeline
on them, then measures what happened. It only detects and describes; it never changes production
code, the contracts or the status mapping.

Four variants (fixed by the session spec):
- V0 control: an unchanged copy.
- V1 rename only: one required column of the order-line export is renamed.
- V2 new status only: the value RTO_INITIATED is written into 25 status cells.
- V3 both changes together.

Every number written by this module is computed from the files and the pipeline's outputs.
"""

import csv
import hashlib
import io
import json
import os
import re
from pathlib import Path

from opsbrain import config
from opsbrain.clean import contracts, mappings
from opsbrain.clean.parsers import normalize_text
from opsbrain.clean.pipeline import (
    DISPATCH_FILE,
    ORDER_LINES_FILE,
    SELLERS_FILE,
    TABLES,
    run_legacy_pipeline,
)
from opsbrain.store.db import get_connection

# ---------------------------------------------------------------- the fixed spec

VARIANTS = ("V0", "V1", "V2", "V3")
# variant -> (rename the column?, write the new status?)
VARIANT_CHANGES = {
    "V0": (False, False),
    "V1": (True, False),
    "V2": (False, True),
    "V3": (True, True),
}
VARIANT_TEXT = {
    "V0": "control, unchanged copy",
    "V1": "rename only, invoice_no renamed to invoice_number",
    "V2": "new status only, RTO_INITIATED in 25 status cells",
    "V3": "rename and new status together",
}

MANIFEST_FILE = "source_manifest.json"
SOURCE_FILES = (SELLERS_FILE, ORDER_LINES_FILE, DISPATCH_FILE, MANIFEST_FILE)

# The renamed column (approved by the owner): a column the pipeline requires.
RENAME_FILE = ORDER_LINES_FILE
RENAME_OLD = "invoice_no"
RENAME_NEW = "invoice_number"

# The new status value and where it goes.
STATUS_COLUMN = "status_text"
NEW_STATUS = "RTO_INITIATED"
NEW_STATUS_ROWS = 25

# Verdict labels (assigned by code, fixed by the spec).
DETECTED_STOP = "DETECTED_STOP"
STOPPED_UNCLEAR = "STOPPED_UNCLEAR"
QUARANTINED_WITH_REASON = "QUARANTINED_WITH_REASON"
SILENT_PASS = "SILENT_PASS"
SILENT_WRONG = "SILENT_WRONG"
CONTROL_OK = "CONTROL_OK"
CONTROL_BROKEN = "CONTROL_BROKEN"
VERDICTS = (
    DETECTED_STOP,
    STOPPED_UNCLEAR,
    QUARANTINED_WITH_REASON,
    SILENT_PASS,
    SILENT_WRONG,
    CONTROL_OK,
    CONTROL_BROKEN,
)
# Verdicts that are findings: the session must stop after the write-up if any appears.
FINDING_VERDICTS = (SILENT_PASS, SILENT_WRONG, STOPPED_UNCLEAR)

ACCOUNTING_NOT_AVAILABLE = "not available: the pipeline stopped and wrote no output tables"
ERROR_TEXT_MAX_CHARS = 300

# Where everything is written. The mutated copies and the pipeline outputs go to
# data/tmp/curveball1/<variant>/; the generated results file goes to docs/curveballs/.
OUTPUT_ROOT = config.TMP_DIR / "curveball1"
RESULTS_DOC = config.PROJECT_ROOT / "docs" / "curveballs" / "curveball_1_results.md"
RESULT_FILE_NAME = "result.json"

# Folders the outputs may never land in (PROTECTED_DATA_DIRS adds raw, legacy and hidden truth).
FORBIDDEN_OUTPUT_DIRS = (
    config.SILVER_DIR,
    config.BRONZE_DIR,
    config.LEGACY_DIR,
    config.APP_DB_PATH.parent,
    config.RAW_DIR,
    *config.PROTECTED_DATA_DIRS,
)

# The three output tables of each source (for row accounting).
SOURCE_TABLES = {
    "order_lines": (
        "silver_order_lines",
        "quarantine_order_lines",
        "dropped_duplicates_order_lines",
    ),
    "dispatch": ("silver_dispatch", "quarantine_dispatch", "dropped_duplicates_dispatch"),
}
SOURCE_FILE_OF = {"order_lines": ORDER_LINES_FILE, "dispatch": DISPATCH_FILE}
QUARANTINE_TABLES = ("quarantine_order_lines", "quarantine_dispatch")


# ---------------------------------------------------------------- path guard


def _same_or_inside(path: Path, folder: Path) -> bool:
    """True if `path` is `folder` or below it (case-insensitive on Windows)."""
    target = os.path.normcase(str(folder))
    return any(os.path.normcase(str(p)) == target for p in (path, *path.parents))


def check_output_folder(path, root=OUTPUT_ROOT) -> Path:
    """Refuse any output folder that is not a safe place. Returns the resolved path.

    Refused: drive C:, outside the project, data/silver, data/bronze, data/legacy, data/app,
    data/raw, the hidden-truth folder, and anything not inside `root`
    (data/tmp/curveball1 by default; tests pass their own temporary folder).
    """
    resolved = Path(path).resolve()
    resolved_root = Path(root).resolve()
    for candidate in (resolved, resolved_root):
        if candidate.drive.upper() == "C:":
            raise ValueError(f"Refusing output folder {candidate}: nothing may be written on C:.")
        if not _same_or_inside(candidate, config.PROJECT_ROOT.resolve()):
            raise ValueError(f"Refusing output folder {candidate}: outside the project folder.")
        for folder in FORBIDDEN_OUTPUT_DIRS:
            if _same_or_inside(candidate, folder.resolve()):
                raise ValueError(f"Refusing output folder {candidate}: protected data folder.")
    if not _same_or_inside(resolved, resolved_root):
        raise ValueError(f"Refusing output folder {resolved}: not inside {resolved_root}.")
    return resolved


# ---------------------------------------------------------------- spec checks


def check_new_status_is_unmapped() -> None:
    """Stop if RTO_INITIATED is already part of the declared status mapping."""
    key = normalize_text(NEW_STATUS)
    canonical = {normalize_text(value) for value in mappings.ORDER_STATUS}
    allowed = {normalize_text(value) for value in contracts.STATUS_VALUES}
    if key in mappings.STATUS_LOOKUP or key in canonical or key in allowed:
        raise ValueError(f"{NEW_STATUS} is already in the declared status mapping: stop and ask.")


def check_rename_target() -> None:
    """Stop if the renamed column is not one the order-line export requires."""
    expected = contracts.EXPECTED_HEADERS[RENAME_FILE]
    if RENAME_OLD not in expected or RENAME_NEW in expected:
        raise ValueError("The rename target is not a required column: stop and ask.")


# ---------------------------------------------------------------- reading CSV text exactly

_PHYSICAL_LINE = re.compile(r"[^\r\n]*(?:\r\n|\n|\r)|[^\r\n]+\Z")


def split_physical_lines(text: str) -> list:
    """Split text into lines that keep their own line ending (joining them gives the text back)."""
    lines = _PHYSICAL_LINE.findall(text)
    if "".join(lines) != text:
        raise ValueError("Could not split the text into lines without losing characters.")
    return lines


def split_records(lines: list, delimiter: str) -> list:
    """Every CSV record as (first line index, end line index, cells). The header is record 0.

    A record can span several physical lines (a quoted value with a line break inside).
    """
    reader = csv.reader(iter(lines), delimiter=delimiter)
    records, start = [], 0
    for cells in reader:
        end = reader.line_num
        records.append((start, end, cells))
        start = end
    return records


def _line_ending(line: str) -> str:
    for ending in ("\r\n", "\n", "\r"):
        if line.endswith(ending):
            return ending
    return ""


def write_record(cells: list, delimiter: str, ending: str) -> str:
    """One CSV record as text, with the given line ending (empty: no line ending)."""
    buffer = io.StringIO()
    csv.writer(buffer, delimiter=delimiter, lineterminator=ending or "\n").writerow(cells)
    text = buffer.getvalue()
    return text if ending else text[:-1]


def read_records(text: str, delimiter: str) -> list:
    """All records (header first) as lists of cells."""
    return [cells for _, _, cells in split_records(split_physical_lines(text), delimiter)]


# ---------------------------------------------------------------- the mutation


def mutate_order_lines(text: str, delimiter: str, rename: bool, add_status: bool):
    """Return (mutated text, info). Only the changed records are written again; every other
    physical line is kept exactly as it was.

    info = {"renamed": [old, new] or None, "status_rows": [data row numbers changed]}.
    Data row numbers are 1-based and count records after the header (the pipeline's
    source_row_number).
    """
    lines = split_physical_lines(text)
    records = split_records(lines, delimiter)
    if not records:
        raise ValueError("The order-line export is empty (no header).")
    header = records[0][2]
    replaced = {}
    info = {"renamed": None, "status_rows": []}

    if rename:
        if header.count(RENAME_OLD) != 1:
            raise ValueError(f"Column {RENAME_OLD!r} is not in the header exactly once.")
        replaced[0] = [RENAME_NEW if cell == RENAME_OLD else cell for cell in header]
        info["renamed"] = [RENAME_OLD, RENAME_NEW]

    if add_status:
        if header.count(STATUS_COLUMN) != 1:
            raise ValueError(f"Column {STATUS_COLUMN!r} is not in the header exactly once.")
        column = header.index(STATUS_COLUMN)
        for number in range(1, len(records)):
            if len(info["status_rows"]) == NEW_STATUS_ROWS:
                break
            cells = records[number][2]
            if column < len(cells) and cells[column].strip():
                changed = list(cells)
                changed[column] = NEW_STATUS
                replaced[number] = changed
                info["status_rows"].append(number)
        if len(info["status_rows"]) != NEW_STATUS_ROWS:
            raise ValueError(f"Fewer than {NEW_STATUS_ROWS} rows have a non-empty status.")

    pieces = []
    for index, (start, end, _cells) in enumerate(records):
        if index in replaced:
            ending = _line_ending(lines[end - 1])
            pieces.append(write_record(replaced[index], delimiter, ending))
        else:
            pieces.append("".join(lines[start:end]))
    return "".join(pieces), info


def compare_cell_texts(original: str, mutated: str, delimiter: str) -> dict:
    """Compare two CSV texts cell by cell. Lists every header change and every cell change."""
    a = read_records(original, delimiter)
    b = read_records(mutated, delimiter)
    header = a[0] if a else []
    header_changes, cell_changes = [], []
    for position, (old, new) in enumerate(zip(header, b[0] if b else [], strict=False)):
        if old != new:
            header_changes.append([position, old, new])
    for number, (row_a, row_b) in enumerate(zip(a[1:], b[1:], strict=False), start=1):
        for position, (old, new) in enumerate(zip(row_a, row_b, strict=False)):
            if old != new:
                name = header[position] if position < len(header) else str(position)
                cell_changes.append([number, name, old, new])
    return {
        "data_rows_original": max(len(a) - 1, 0),
        "data_rows_mutated": max(len(b) - 1, 0),
        "same_row_count": len(a) == len(b),
        "same_column_counts": len(a) == len(b)
        and all(len(x) == len(y) for x, y in zip(a, b, strict=True)),
        "header_changes": header_changes,
        "cell_changes": cell_changes,
    }


def fingerprint_folder(folder) -> dict:
    """SHA-256 of every file in a folder (to prove the originals were not changed)."""
    return {
        p.name: hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(Path(folder).iterdir())
        if p.is_file()
    }


def build_variant_input(variant: str, source_dir, input_dir) -> dict:
    """Copy the four source files into input_dir: byte for byte, except the order-line export,
    which gets the variant's changes. The folder must not exist yet. Returns the mutation info."""
    source_dir, input_dir = Path(source_dir), Path(input_dir)
    present = sorted(p.name for p in source_dir.iterdir())
    if sorted(SOURCE_FILES) != present:
        raise ValueError(f"Unexpected source folder content: {present}")
    rename, add_status = VARIANT_CHANGES[variant]
    entry = contracts.load_manifest(source_dir)["files"][ORDER_LINES_FILE]
    input_dir.mkdir(parents=True, exist_ok=False)
    info = {"renamed": None, "status_rows": []}
    for name in SOURCE_FILES:
        data = (source_dir / name).read_bytes()
        if name == ORDER_LINES_FILE and (rename or add_status):
            text, info = mutate_order_lines(
                data.decode(entry["encoding"]), entry["delimiter"], rename, add_status
            )
            data = text.encode(entry["encoding"])
        (input_dir / name).write_bytes(data)
    return info


# ---------------------------------------------------------------- running the pipeline


def clean_error_text(message: str) -> str:
    """Error text safe to store: project paths shortened, other drive paths hidden, one line,
    at most ERROR_TEXT_MAX_CHARS characters."""
    root = config.PROJECT_ROOT.resolve()
    for form in sorted({str(root), root.as_posix()}, key=len, reverse=True):
        message = re.sub(re.escape(form), "<project>", message, flags=re.IGNORECASE)
    message = re.sub(r"[A-Za-z]:[\\/][^\s'\",;\]]*", "<path>", message)
    message = " ".join(message.split())
    return message[:ERROR_TEXT_MAX_CHARS]


def names_any(message: str, words) -> bool:
    """True if the message names one of the words as a whole word (case-insensitive)."""
    for word in words:
        pattern = rf"(?<![A-Za-z0-9_]){re.escape(word)}(?![A-Za-z0-9_])"
        if re.search(pattern, message, flags=re.IGNORECASE):
            return True
    return False


def change_words(variant: str) -> list:
    """The words a stop message must contain to name this variant's change."""
    rename, add_status = VARIANT_CHANGES[variant]
    words = [RENAME_OLD, RENAME_NEW] if rename else []
    return words + ([NEW_STATUS] if add_status else [])


def run_and_capture(input_dir, silver_db, words) -> dict:
    """Run the unchanged pipeline. A stop is a measured outcome, not a crash of this module."""
    silver_db = Path(silver_db)
    try:
        run_legacy_pipeline(input_dir, silver_db)
    except Exception as error:  # noqa: BLE001 - every kind of stop is recorded as a result
        full = clean_error_text(f"{type(error).__name__}: {error}")
        uncut = " ".join(f"{type(error).__name__}: {error}".split())
        return {
            "completed": False,
            "error_class": type(error).__name__,
            "error_text": full,
            "names_change": names_any(uncut, words),
            "silver_written": silver_db.exists(),
        }
    return {
        "completed": True,
        "error_class": None,
        "error_text": None,
        "names_change": None,
        "silver_written": silver_db.exists(),
    }


# ---------------------------------------------------------------- reading the outputs


def _query(db, sql: str) -> list:
    con = get_connection(db, read_only=True)
    try:
        return con.execute(sql).fetchall()
    finally:
        con.close()


def read_outputs(db) -> dict:
    """Row count of every table, quarantine counts per reason|detail, and the run summary."""
    if not Path(db).is_file():
        raise FileNotFoundError(f"Output database not found: {db}")
    table_counts = {name: _query(db, f"SELECT count(*) FROM {name}")[0][0] for name in TABLES}
    quarantine = {}
    for table in QUARANTINE_TABLES:
        rows = _query(db, f"SELECT reason, detail, count(*) FROM {table} GROUP BY ALL ORDER BY ALL")
        quarantine[table] = {f"{reason}|{detail}": count for reason, detail, count in rows}
    summary = dict(_query(db, "SELECT name, value FROM run_summary ORDER BY name"))
    return {"table_counts": table_counts, "quarantine_counts": quarantine, "run_summary": summary}


def compare_with_real(outputs: dict, real: dict) -> dict:
    """Does the control run equal the real silver values? Lists every differing measure."""
    differences = []
    for section in ("table_counts", "run_summary"):
        names = sorted(set(outputs[section]) | set(real[section]))
        differences += [
            f"{section}.{n}" for n in names if outputs[section].get(n) != real[section].get(n)
        ]
    for table in QUARANTINE_TABLES:
        mine = outputs["quarantine_counts"].get(table, {})
        theirs = real["quarantine_counts"].get(table, {})
        differences += [
            f"quarantine_counts.{table}.{k}"
            for k in sorted(set(mine) | set(theirs))
            if mine.get(k) != theirs.get(k)
        ]
    return {"matches": not differences, "differences": differences}


def line_key_of(cells: dict):
    """The pipeline's business key order_ref|line_no, or None if the line number is not valid."""
    order_ref, line_no = cells.get("order_ref", ""), cells.get("line_no", "")
    if not (order_ref and line_no.isascii() and line_no.isdigit() and int(line_no) > 0):
        return None
    return f"{order_ref}|{int(line_no)}"


def injected_line_keys(text: str, delimiter: str, rows: list) -> dict:
    """{data row number: business key} for the changed rows, read from the mutated copy."""
    records = read_records(text, delimiter)
    header = [cell.strip() for cell in records[0]]
    keys = {}
    for number in rows:
        cells = dict(zip(header, (c.strip() for c in records[number]), strict=False))
        keys[number] = line_key_of(cells)
    return keys


def trace_injected_rows(db, keys: dict) -> dict:
    """Where did each changed row end up? Counts of the fates (a) to (e) and two extra numbers.

    (a) in the clean table with RTO_INITIATED unchanged; (b) in the clean table with another
    status; (c) in quarantine; (d) nowhere (silently dropped); (e) in the dropped-duplicates
    table (a declared exclusion, never counted as a silent drop).
    """
    rows = set(keys)
    silver = _query(db, "SELECT source_row_number, status, line_key FROM silver_order_lines")
    quarantine = _query(db, "SELECT source_row_number, reason, detail FROM quarantine_order_lines")
    dropped_rows = _query(db, "SELECT source_row_number FROM dropped_duplicates_order_lines")
    dropped = {number for (number,) in dropped_rows}
    silver_status = {number: status for number, status, _ in silver if number in rows}
    quarantined = {number: (r, d) for number, r, d in quarantine if number in rows}
    other_keys = {key for number, _, key in silver if number not in rows}

    fates = {"a_clean_unchanged": 0, "b_mapped_to_other_status": 0, "c_quarantined": 0,
             "d_dropped_silently": 0, "e_declared_exclusion": 0}  # fmt: skip
    places_per_row = []
    for number in sorted(rows):
        places = 0
        if number in silver_status:
            places += 1
            if normalize_text(str(silver_status[number])) == normalize_text(NEW_STATUS):
                fates["a_clean_unchanged"] += 1
            else:
                fates["b_mapped_to_other_status"] += 1
        if number in quarantined:
            places += 1
            fates["c_quarantined"] += 1
        if number in dropped:
            places += 1
            fates["e_declared_exclusion"] += 1
        if places == 0:
            fates["d_dropped_silently"] += 1
        places_per_row.append(places)
    status_reason = ("STATUS_UNMAPPED", STATUS_COLUMN)
    unmapped = sum(1 for value in quarantined.values() if value == status_reason)
    return {
        "rows_changed": len(rows),
        "fates": fates,
        "quarantined_as_status_unmapped": unmapped,
        "quarantine_reasons": sorted({f"{r}|{d}" for r, d in quarantined.values()}),
        "rows_in_more_than_one_place": sum(1 for p in places_per_row if p > 1),
        "key_still_in_clean_table_via_another_row": sum(
            1 for key in keys.values() if key is not None and key in other_keys
        ),
    }


def count_data_rows(path, entry: dict) -> int:
    """Number of data records in a CSV file (header excluded), read like the pipeline reads it."""
    with open(path, encoding=entry["encoding"], newline="") as handle:
        return max(sum(1 for _ in csv.reader(handle, delimiter=entry["delimiter"])) - 1, 0)


def row_accounting(input_rows: dict, table_counts) -> dict:
    """Input rows = clean + quarantined + dropped duplicates, per source; or 'not available'."""
    if table_counts is None:
        return {"available": False, "text": ACCOUNTING_NOT_AVAILABLE}
    result = {"available": True}
    for source, (silver, quarantine, dropped) in SOURCE_TABLES.items():
        total = table_counts[silver] + table_counts[quarantine] + table_counts[dropped]
        result[source] = {
            "input_rows": input_rows[source],
            "clean_rows": table_counts[silver],
            "quarantined_rows": table_counts[quarantine],
            "dropped_duplicate_rows": table_counts[dropped],
            "closes": input_rows[source] == total,
        }
    result["closes"] = all(result[s]["closes"] for s in SOURCE_TABLES)
    return result


# ---------------------------------------------------------------- verdicts


def assign_verdict(variant: str, completed: bool, names_change, trace, matches_real) -> str:
    """The verdict label for one variant (rules approved by the owner, point 7 of the plan)."""
    if variant == "V0":
        return CONTROL_OK if completed and matches_real else CONTROL_BROKEN
    if not completed:
        return DETECTED_STOP if names_change else STOPPED_UNCLEAR
    rename, add_status = VARIANT_CHANGES[variant]
    fates = trace["fates"] if trace else {}
    if fates.get("b_mapped_to_other_status", 0) or fates.get("d_dropped_silently", 0):
        return SILENT_WRONG
    if rename or fates.get("a_clean_unchanged", 0):
        return SILENT_PASS
    every_row_quarantined = (
        add_status
        and trace is not None
        and trace["rows_changed"] > 0
        and fates["c_quarantined"] == trace["rows_changed"]
    )
    if every_row_quarantined:
        return QUARANTINED_WITH_REASON
    # Anything else (for example rows only in the dropped-duplicates table): nothing recorded the
    # new status for every changed row, so it is a silent pass.
    return SILENT_PASS


# ---------------------------------------------------------------- one variant, end to end


def run_variant(
    variant: str,
    source_dir=config.LEGACY_DIR,
    out_root=OUTPUT_ROOT,
    real_silver_db=config.SILVER_LEGACY_DB,
) -> dict:
    """Build the variant's copy, run the pipeline on it, measure, and write result.json."""
    if variant not in VARIANTS:
        raise ValueError(f"Unknown variant {variant!r}; choose one of {VARIANTS}.")
    check_new_status_is_unmapped()
    check_rename_target()
    folder = check_output_folder(Path(out_root) / variant, out_root)
    if folder.exists():
        raise FileExistsError(f"{folder.name} already exists: remove it by hand to run it again.")
    source_dir = Path(source_dir)
    before = fingerprint_folder(source_dir)

    input_dir = folder / "input"
    info = build_variant_input(variant, source_dir, input_dir)
    entries = contracts.load_manifest(input_dir)["files"]
    entry = entries[ORDER_LINES_FILE]
    original_text = (source_dir / ORDER_LINES_FILE).read_bytes().decode(entry["encoding"])
    mutated_text = (input_dir / ORDER_LINES_FILE).read_bytes().decode(entry["encoding"])
    cells = compare_cell_texts(original_text, mutated_text, entry["delimiter"])
    unchanged_copies = [
        name
        for name in SOURCE_FILES
        if name != ORDER_LINES_FILE
        and (source_dir / name).read_bytes() == (input_dir / name).read_bytes()
    ]

    silver_db = folder / "silver.duckdb"
    pipeline = run_and_capture(input_dir, silver_db, change_words(variant))

    outputs, trace, control = None, None, None
    if pipeline["completed"]:
        outputs = read_outputs(silver_db)
        if info["status_rows"]:
            keys = injected_line_keys(mutated_text, entry["delimiter"], info["status_rows"])
            trace = trace_injected_rows(silver_db, keys)
    if variant == "V0" and outputs is not None:
        control = compare_with_real(outputs, read_outputs(real_silver_db))
    input_rows = {
        source: count_data_rows(input_dir / name, entries[name])
        for source, name in SOURCE_FILE_OF.items()
    }

    if fingerprint_folder(source_dir) != before:
        raise RuntimeError("The original source files changed during the run: stop and report.")

    result = {
        "variant": variant,
        "description": VARIANT_TEXT[variant],
        "mutation": {
            "file": ORDER_LINES_FILE,
            "renamed": info["renamed"],
            "status_rows": info["status_rows"],
            "new_status": NEW_STATUS if info["status_rows"] else None,
            "cell_check": {
                "same_row_count": cells["same_row_count"],
                "same_column_counts": cells["same_column_counts"],
                "data_rows": cells["data_rows_mutated"],
                "header_changes": cells["header_changes"],
                "changed_cells": len(cells["cell_changes"]),
                "changed_cells_outside_status": sum(
                    1 for c in cells["cell_changes"] if c[1] != STATUS_COLUMN
                ),
            },
            "byte_identical_copies": unchanged_copies,
        },
        "pipeline": pipeline,
        "table_counts": outputs["table_counts"] if outputs else None,
        "quarantine_counts": outputs["quarantine_counts"] if outputs else None,
        "injected_rows": trace,
        "accounting": row_accounting(input_rows, outputs["table_counts"] if outputs else None),
        "control": control,
        "originals_unchanged": True,
    }
    result["verdict"] = assign_verdict(
        variant,
        pipeline["completed"],
        pipeline["names_change"],
        trace,
        control["matches"] if control else None,
    )
    (folder / RESULT_FILE_NAME).write_text(
        json.dumps(result, indent=2, sort_keys=True), encoding="utf-8"
    )
    return result


# ---------------------------------------------------------------- results file


def verdict_line(variant: str, verdict: str) -> str:
    """The one line per variant that the write-up quotes word for word."""
    return f"- {variant} ({VARIANT_TEXT[variant]}): {verdict}"


def _yes(value) -> str:
    return "yes" if value else "no"


def _variant_section(result: dict) -> list:
    variant = result["variant"]
    mutation, pipeline = result["mutation"], result["pipeline"]
    check = mutation["cell_check"]
    lines = [f"## {variant}: {VARIANT_TEXT[variant]}", "", f"Verdict: {result['verdict']}", ""]
    lines += [
        "Mutation check (mutated copy against the original, cell by cell):",
        "",
        f"- header changes: {check['header_changes'] or 'none'}",
        f"- status cells set to {NEW_STATUS}: {len(mutation['status_rows'])}"
        + (f" (data rows {mutation['status_rows']})" if mutation["status_rows"] else ""),
        (
            f"- changed cells: {check['changed_cells']}, of which outside the status column: "
            f"{check['changed_cells_outside_status']}"
        ),
        (
            f"- same row count: {_yes(check['same_row_count'])}; same column counts: "
            f"{_yes(check['same_column_counts'])}; data rows: {check['data_rows']}"
        ),
        f"- copied byte for byte: {', '.join(mutation['byte_identical_copies'])}",
        "",
        "Pipeline:",
        "",
        f"- completed: {_yes(pipeline['completed'])}",
    ]
    if not pipeline["completed"]:
        text = str(pipeline["error_text"]).replace("`", "'")
        lines += [
            f"- error class: {pipeline['error_class']}",
            f"- error text (first {ERROR_TEXT_MAX_CHARS} characters): `{text}`",
            f"- message names the change: {_yes(pipeline['names_change'])}",
        ]
    lines += [f"- output database written: {_yes(pipeline['silver_written'])}", ""]
    if result["table_counts"]:
        lines += ["Row counts per output table:", "", "| table | rows |", "|---|---|"]
        lines += [f"| {k} | {v} |" for k, v in result["table_counts"].items()]
        lines += [
            "",
            "Quarantine counts per reason|detail:",
            "",
            "| table | reason|detail | rows |",
        ]
        lines += ["|---|---|---|"]
        for table, counts in result["quarantine_counts"].items():
            lines += [f"| {table} | {k} | {v} |" for k, v in counts.items()]
        lines += [""]
    else:
        lines += ["Row counts per output table: none (no output tables were written).", ""]
    trace = result["injected_rows"]
    if trace:
        lines += [f"Fate of the {trace['rows_changed']} rows carrying {NEW_STATUS}:", ""]
        lines += ["| fate | rows |", "|---|---|"]
        lines += [f"| {k} | {v} |" for k, v in trace["fates"].items()]
        lines += [
            "",
            (
                f"- quarantined as STATUS_UNMAPPED|{STATUS_COLUMN}: "
                f"{trace['quarantined_as_status_unmapped']}"
            ),
            f"- quarantine reasons seen: {', '.join(trace['quarantine_reasons']) or 'none'}",
            f"- rows found in more than one place: {trace['rows_in_more_than_one_place']}",
            (
                "- rows whose order line is still in the clean table through another source row "
                f"(an older or duplicate copy): {trace['key_still_in_clean_table_via_another_row']}"
            ),
            "",
        ]
    elif mutation["status_rows"]:
        lines += [f"Fate of the rows carrying {NEW_STATUS}: not traced (no output tables).", ""]
    accounting = result["accounting"]
    lines += ["Row accounting (input rows = clean + quarantined + dropped duplicates):", ""]
    if accounting["available"]:
        for source in SOURCE_TABLES:
            a = accounting[source]
            lines.append(
                f"- {source}: {a['input_rows']} = {a['clean_rows']} + {a['quarantined_rows']} + "
                f"{a['dropped_duplicate_rows']}; closes: {_yes(a['closes'])}"
            )
    else:
        lines.append(f"- {accounting['text']}")
    lines.append("")
    if result["control"] is not None:
        control = result["control"]
        lines += [
            "Control against the real legacy silver database:",
            "",
            (
                "- all table counts, quarantine counts and run-summary values equal: "
                f"{_yes(control['matches'])}"
            ),
            f"- differing measures: {', '.join(control['differences']) or 'none'}",
            "",
        ]
    return lines


def build_results_markdown(results: dict) -> str:
    """The results file text, from the four result dictionaries (keyed by variant)."""
    lines = [
        "# Curveball 1 results (generated, do not edit by hand)",
        "",
        (
            "Written by `scripts/run_curveball_1.py --report` from "
            "`data/tmp/curveball1/<variant>/result.json` (that folder is git-ignored)."
        ),
        "Every number below was computed by code from the pipeline's outputs.",
        "",
        "## Verdicts",
        "",
    ]
    lines += [verdict_line(v, results[v]["verdict"]) for v in VARIANTS]
    lines.append("")
    for variant in VARIANTS:
        lines += _variant_section(results[variant])
    return "\n".join(lines)


def load_results(out_root=OUTPUT_ROOT) -> dict:
    """Read the four result files. Refuses unless all four exist."""
    paths = {v: Path(out_root) / v / RESULT_FILE_NAME for v in VARIANTS}
    missing = [v for v, p in paths.items() if not p.is_file()]
    if missing:
        raise FileNotFoundError(f"Result files missing for {missing}: run those variants first.")
    return {v: json.loads(p.read_text(encoding="utf-8")) for v, p in paths.items()}


def write_results_markdown(out_root=OUTPUT_ROOT, doc_path=RESULTS_DOC) -> Path:
    """Write the results file from the four result files."""
    text = build_results_markdown(load_results(out_root))
    doc_path = Path(doc_path)
    doc_path.parent.mkdir(parents=True, exist_ok=True)
    doc_path.write_text(text + "\n", encoding="utf-8", newline="\n")
    return doc_path
