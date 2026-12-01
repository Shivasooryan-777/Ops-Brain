"""Session 4.4a: Curveball 1 (schema change). Mutation, path guard, verdicts, run script, scans.

Most tests use tiny hand-built exports (real column names, a few rows) in pytest's temporary
folder. One module fixture reads the real order-line export once, in memory, to prove the real
mutation changes only the intended header name and 25 status cells.
Words that the scans look for are built from pieces here.
"""

import csv
import hashlib
import importlib.util
import io
import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from support_llm import assert_network_blocked, block_network  # noqa: F401 - autouse block

from opsbrain import config
from opsbrain.clean import contracts, mappings
from opsbrain.clean.parsers import normalize_text
from opsbrain.clean.pipeline import ORDER_LINE_COLUMNS, run_legacy_pipeline
from opsbrain.curveballs import schema_change as sc

ROOT = config.PROJECT_ROOT
SCRIPT_PATH = ROOT / "scripts" / "run_curveball_1.py"
NEW_CODE_FILES = [
    ROOT / "src" / "opsbrain" / "curveballs" / "__init__.py",
    ROOT / "src" / "opsbrain" / "curveballs" / "schema_change.py",
    SCRIPT_PATH,
    Path(__file__),
    Path(__file__).parent / "test_curveball_1_writeup.py",
]
NOTES_COLUMN = "seller" + "_notes"
DELIVERED_TEXT = "Delivered"

# ---------------------------------------------------------------- tiny hand-built exports

ORDER_HEADER = contracts.EXPECTED_HEADERS[sc.ORDER_LINES_FILE]
TINY_ROWS = 31  # 30 order lines plus one older copy of line 1


def tiny_order_rows() -> list:
    """30 order lines (row 3 has a blank status, row 2 a quoted amount) and, as row 31, an older
    copy of row 1 with another status (it loses to row 1 on last_updated)."""
    rows = []
    for i in range(1, 31):
        rows.append({
            "invoice_no": f"INV/2017-18/{i:07d}", "order_ref": f"ord{i:03d}", "line_no": "1",
            "product_ref": f"prod{i:03d}", "seller_code": "SLR-00001",
            "order_date": "01-01-2018 10:00", "last_updated": "02-01-2018 10:00",
            "status_text": "" if i == 3 else DELIVERED_TEXT, "payment_mode": "COD",
            "customer_pincode": "411001", "unit_price_inr": "₹1,234.50" if i == 2 else "100.00",
            "freight_inr": "10.0",
        })  # fmt: skip
    older = dict(rows[0], last_updated="01-01-2018 12:00", status_text="shipped")
    return rows + [older]


def csv_text(header: list, rows: list, ending: str) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator=ending)
    writer.writerow(header)
    for row in rows:
        writer.writerow([row[c] for c in header])
    return buffer.getvalue()


def write_tiny_source(folder: Path, ending: str = "\r\n") -> Path:
    """A complete tiny source folder: manifest, sellers, order lines, dispatch."""
    folder.mkdir(parents=True)
    manifest = {"files": {
        sc.SELLERS_FILE: {"delimiter": ",", "encoding": "utf-8"},
        sc.ORDER_LINES_FILE: {"delimiter": ",", "encoding": "utf-8",
                              "date_format": "%d-%m-%Y %H:%M"},
        sc.DISPATCH_FILE: {"delimiter": ",", "encoding": "utf-8", "date_format": "%d/%m/%Y"},
    }}  # fmt: skip
    (folder / sc.MANIFEST_FILE).write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    seller_header = contracts.EXPECTED_HEADERS[sc.SELLERS_FILE]
    sellers = [
        ["SLR-00001", "Alpha Traders", "Pune", "411001", ""],
        ["SLR-00002", "Beta Stores", "Delhi", "110001", ""],
    ]
    seller_rows = [dict(zip(seller_header, s, strict=True)) for s in sellers]
    (folder / sc.SELLERS_FILE).write_bytes(csv_text(seller_header, seller_rows, ending).encode())
    order_text = csv_text(ORDER_HEADER, tiny_order_rows(), ending)
    (folder / sc.ORDER_LINES_FILE).write_bytes(order_text.encode("utf-8"))
    dispatch_header = contracts.EXPECTED_HEADERS[sc.DISPATCH_FILE]
    dispatch = [dict(zip(dispatch_header, ["AWB0001", "ord001", "01/01/2018", "05/01/2018",
                                           "03/01/2018", "Delivered", "03/01/2018"], strict=True))]  # fmt: skip
    (folder / sc.DISPATCH_FILE).write_bytes(csv_text(dispatch_header, dispatch, ending).encode())
    return folder


def tiny_order_text(ending: str = "\n") -> str:
    return csv_text(ORDER_HEADER, tiny_order_rows(), ending)


def expected_status_rows(text: str) -> list:
    """Independent check: the first 25 data rows (csv module directly) with a non-empty status."""
    records = list(csv.reader(io.StringIO(text, newline="")))
    column = records[0].index(sc.STATUS_COLUMN)
    found = [n for n, cells in enumerate(records[1:], start=1) if cells[column].strip()]
    return found[: sc.NEW_STATUS_ROWS]


def sha_folder(folder: Path) -> dict:
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(folder.iterdir())}


@pytest.fixture(scope="module")
def tiny(tmp_path_factory):
    """Run all four variants once on the tiny export. The tiny 'real' database is the pipeline's
    own output on the unchanged tiny export."""
    base = tmp_path_factory.mktemp("curveball1")
    source = write_tiny_source(base / "source")
    before = sha_folder(source)
    real_db = base / "real" / "silver.duckdb"
    run_legacy_pipeline(source, real_db)
    out_root = base / "out"
    results = {v: sc.run_variant(v, source, out_root, real_db) for v in sc.VARIANTS}
    return SimpleNamespace(source=source, before=before, real_db=real_db, out_root=out_root,
                           results=results)  # fmt: skip


# ---------------------------------------------------------------- fixed spec


def test_network_is_blocked():
    assert_network_blocked()


def test_verdict_labels_are_named_constants():
    names = ["DETECTED_STOP", "STOPPED_UNCLEAR", "QUARANTINED_WITH_REASON", "SILENT_PASS",
             "SILENT_WRONG", "CONTROL_OK", "CONTROL_BROKEN"]  # fmt: skip
    assert [getattr(sc, n) for n in names] == names
    assert list(sc.VERDICTS) == names
    assert set(sc.FINDING_VERDICTS) == {sc.SILENT_PASS, sc.SILENT_WRONG, sc.STOPPED_UNCLEAR}


def test_the_four_variants_are_fixed():
    assert sc.VARIANTS == ("V0", "V1", "V2", "V3")
    assert sc.VARIANT_CHANGES == {"V0": (False, False), "V1": (True, False),
                                  "V2": (False, True), "V3": (True, True)}  # fmt: skip
    assert (sc.NEW_STATUS, sc.NEW_STATUS_ROWS, sc.STATUS_COLUMN) == ("RTO_INITIATED", 25,
                                                                     "status_text")  # fmt: skip


def test_rename_target_is_a_required_column_and_not_the_notes_column():
    assert sc.RENAME_FILE == sc.ORDER_LINES_FILE
    assert (sc.RENAME_OLD, sc.RENAME_NEW) == ("invoice_no", "invoice_number")
    assert sc.RENAME_OLD in contracts.EXPECTED_HEADERS[sc.RENAME_FILE]
    assert sc.RENAME_OLD in ORDER_LINE_COLUMNS
    column = contracts.SILVER_ORDER_LINES_SCHEMA.columns[sc.RENAME_OLD]
    assert column.nullable is False
    assert sc.RENAME_OLD != NOTES_COLUMN
    sc.check_rename_target()


def test_new_name_is_not_an_expected_header_anywhere():
    for header in contracts.EXPECTED_HEADERS.values():
        assert sc.RENAME_NEW not in header


def test_new_status_is_absent_from_the_declared_mapping():
    key = normalize_text(sc.NEW_STATUS)
    assert key not in mappings.STATUS_LOOKUP
    assert key not in {normalize_text(v) for v in mappings.ORDER_STATUS}
    assert key not in {normalize_text(v) for v in contracts.STATUS_VALUES}
    sc.check_new_status_is_unmapped()


def test_check_new_status_stops_if_the_value_were_mapped(monkeypatch):
    patched = dict(mappings.STATUS_LOOKUP, **{normalize_text(sc.NEW_STATUS): "shipped"})
    monkeypatch.setattr(mappings, "STATUS_LOOKUP", patched)
    with pytest.raises(ValueError, match="stop and ask"):
        sc.check_new_status_is_unmapped()


# ---------------------------------------------------------------- mutation (in memory)


@pytest.mark.parametrize("text", ["a\r\nb\nc\rd", "a\nb\n", "", 'x,"q\r\nq"\r\n'])
def test_physical_lines_keep_every_character(text):
    assert "".join(sc.split_physical_lines(text)) == text


def test_rename_only_changes_just_the_header_name():
    text = tiny_order_text()
    mutated, info = sc.mutate_order_lines(text, ",", rename=True, add_status=False)
    check = sc.compare_cell_texts(text, mutated, ",")
    position = ORDER_HEADER.index(sc.RENAME_OLD)
    assert check["header_changes"] == [[position, sc.RENAME_OLD, sc.RENAME_NEW]]
    assert check["cell_changes"] == []
    assert info == {"renamed": [sc.RENAME_OLD, sc.RENAME_NEW], "status_rows": []}
    assert mutated.split("\n", 1)[1] == text.split("\n", 1)[1]


def test_status_changes_exactly_25_cells_in_the_first_non_empty_rows():
    text = tiny_order_text()
    mutated, info = sc.mutate_order_lines(text, ",", rename=False, add_status=True)
    check = sc.compare_cell_texts(text, mutated, ",")
    assert info["status_rows"] == expected_status_rows(text)
    assert len(info["status_rows"]) == sc.NEW_STATUS_ROWS
    assert 3 not in info["status_rows"]  # the blank status row is skipped
    assert check["header_changes"] == []
    assert len(check["cell_changes"]) == sc.NEW_STATUS_ROWS
    for row, column, _old, new in check["cell_changes"]:
        assert column == sc.STATUS_COLUMN and new == sc.NEW_STATUS and row in info["status_rows"]
    assert check["same_row_count"] and check["same_column_counts"]


def test_both_changes_together_touch_only_the_intended_places():
    text = tiny_order_text("\r\n")
    mutated, _info = sc.mutate_order_lines(text, ",", rename=True, add_status=True)
    check = sc.compare_cell_texts(text, mutated, ",")
    assert len(check["header_changes"]) == 1
    assert len(check["cell_changes"]) == sc.NEW_STATUS_ROWS
    assert {c[1] for c in check["cell_changes"]} == {sc.STATUS_COLUMN}
    assert check["data_rows_original"] == check["data_rows_mutated"] == TINY_ROWS


@pytest.mark.parametrize("ending", ["\r\n", "\n"])
def test_unchanged_lines_are_byte_identical_and_endings_are_kept(ending):
    text = tiny_order_text(ending)
    mutated, info = sc.mutate_order_lines(text, ",", rename=True, add_status=True)
    old_lines, new_lines = sc.split_physical_lines(text), sc.split_physical_lines(mutated)
    assert len(old_lines) == len(new_lines)
    differing = {i for i, (a, b) in enumerate(zip(old_lines, new_lines, strict=True)) if a != b}
    assert differing == {0, *info["status_rows"]}
    assert all(line.endswith(ending) for line in new_lines)


def test_quoted_amount_survives_in_a_changed_row():
    text = tiny_order_text()
    mutated, info = sc.mutate_order_lines(text, ",", rename=False, add_status=True)
    assert 2 in info["status_rows"]
    row = sc.read_records(mutated, ",")[2]
    assert row[ORDER_HEADER.index("unit_price_inr")] == "₹1,234.50"


def test_mutation_is_deterministic():
    text = tiny_order_text("\r\n")
    first = sc.mutate_order_lines(text, ",", rename=True, add_status=True)
    second = sc.mutate_order_lines(text, ",", rename=True, add_status=True)
    assert first == second


def test_too_few_non_empty_status_rows_is_refused():
    rows = tiny_order_rows()[:20]
    with pytest.raises(ValueError, match="Fewer than"):
        sc.mutate_order_lines(csv_text(ORDER_HEADER, rows, "\n"), ",", False, True)


def test_rename_of_a_missing_column_is_refused():
    header = [c for c in ORDER_HEADER if c != sc.RENAME_OLD]
    with pytest.raises(ValueError, match="exactly once"):
        sc.mutate_order_lines(",".join(header) + "\n", ",", True, False)


# ---------------------------------------------------------------- copies on disk (tiny)


def test_variant_copy_is_deterministic_and_originals_unchanged(tmp_path):
    source = write_tiny_source(tmp_path / "source")
    before = sha_folder(source)
    sc.build_variant_input("V3", source, tmp_path / "a")
    sc.build_variant_input("V3", source, tmp_path / "b")
    assert sha_folder(tmp_path / "a") == sha_folder(tmp_path / "b")
    assert sha_folder(source) == before


def test_control_copy_is_byte_identical(tmp_path):
    source = write_tiny_source(tmp_path / "source")
    sc.build_variant_input("V0", source, tmp_path / "copy")
    assert sha_folder(tmp_path / "copy") == sha_folder(source)


def test_only_the_order_line_file_differs_in_a_mutated_copy(tmp_path):
    source = write_tiny_source(tmp_path / "source")
    sc.build_variant_input("V2", source, tmp_path / "copy")
    original, copy = sha_folder(source), sha_folder(tmp_path / "copy")
    assert [n for n in original if original[n] != copy[n]] == [sc.ORDER_LINES_FILE]


def test_existing_input_folder_is_refused(tmp_path):
    source = write_tiny_source(tmp_path / "source")
    (tmp_path / "copy").mkdir()
    with pytest.raises(FileExistsError):
        sc.build_variant_input("V0", source, tmp_path / "copy")


# ---------------------------------------------------------------- real export (read once)


@pytest.fixture(scope="module")
def real():
    """Read the real order-line export once and mutate it in memory (nothing is written)."""
    assert (config.LEGACY_DIR / sc.MANIFEST_FILE).is_file(), "data/legacy is missing"
    before = sc.fingerprint_folder(config.LEGACY_DIR)
    entry = contracts.load_manifest(config.LEGACY_DIR)["files"][sc.ORDER_LINES_FILE]
    text = (config.LEGACY_DIR / sc.ORDER_LINES_FILE).read_bytes().decode(entry["encoding"])
    mutated, info = sc.mutate_order_lines(text, entry["delimiter"], True, True)
    again, _ = sc.mutate_order_lines(text, entry["delimiter"], True, True)
    check = sc.compare_cell_texts(text, mutated, entry["delimiter"])
    return SimpleNamespace(before=before, text=text, mutated=mutated, again=again, info=info,
                           check=check)  # fmt: skip


def test_real_mutation_changes_only_the_header_name_and_25_status_cells(real):
    position = ORDER_HEADER.index(sc.RENAME_OLD)
    assert real.check["header_changes"] == [[position, sc.RENAME_OLD, sc.RENAME_NEW]]
    assert len(real.check["cell_changes"]) == sc.NEW_STATUS_ROWS
    assert [c[0] for c in real.check["cell_changes"]] == real.info["status_rows"]
    assert {(c[1], c[3]) for c in real.check["cell_changes"]} == {(sc.STATUS_COLUMN,
                                                                   sc.NEW_STATUS)}  # fmt: skip
    assert real.check["same_row_count"] and real.check["same_column_counts"]
    assert real.check["data_rows_original"] == real.check["data_rows_mutated"] > 0


def test_real_mutation_picks_the_first_25_non_empty_status_rows(real):
    assert real.info["status_rows"] == expected_status_rows(real.text)


def test_real_mutation_is_deterministic(real):
    assert real.mutated == real.again


def test_real_originals_unchanged(real):
    assert sc.fingerprint_folder(config.LEGACY_DIR) == real.before


# ---------------------------------------------------------------- path guard


@pytest.mark.parametrize(
    "target",
    [
        config.SILVER_DIR / "curveball1" / "V0",
        config.BRONZE_DIR / "curveball1" / "V0",
        config.LEGACY_DIR / "curveball1" / "V0",
        config.APP_DB_PATH.parent / "curveball1" / "V0",
        config.RAW_DIR / "curveball1" / "V0",
        Path("C:/curveball1/V0"),
        ROOT.parent / "outside_ops_brain" / "V0",
        config.TMP_DIR / "not_curveball1" / "V0",
    ],
    ids=["silver", "bronze", "legacy", "app", "raw", "drive_c", "outside", "other_tmp"],
)
def test_output_guard_refuses_unsafe_folders(target):
    with pytest.raises(ValueError, match="Refusing"):
        sc.check_output_folder(target)
    assert not target.exists()


@pytest.mark.parametrize("root", [config.SILVER_DIR, config.APP_DB_PATH.parent, Path("C:/cb")])
def test_output_guard_refuses_an_unsafe_root(root):
    with pytest.raises(ValueError, match="Refusing"):
        sc.check_output_folder(root / "V0", root)


def test_output_guard_accepts_the_curveball_folder():
    assert sc.OUTPUT_ROOT == ROOT / "data" / "tmp" / "curveball1"
    assert sc.check_output_folder(sc.OUTPUT_ROOT / "V2") == (sc.OUTPUT_ROOT / "V2").resolve()


def test_run_variant_refuses_silver_before_writing_anything(tmp_path):
    with pytest.raises(ValueError, match="Refusing"):
        sc.run_variant("V0", tmp_path, config.SILVER_DIR, tmp_path / "x.duckdb")
    assert not (config.SILVER_DIR / "V0").exists()


# ---------------------------------------------------------------- error text and naming


def test_error_text_hides_paths_and_is_cut():
    root = str(ROOT.resolve())
    message = f"Missing file {root}\\data\\x.csv and E:\\private\\y.csv " + "z" * 400
    text = sc.clean_error_text(message)
    assert root not in text and "<project>" in text and "<path>" in text
    assert "private" not in text and len(text) == sc.ERROR_TEXT_MAX_CHARS


def test_names_any_matches_whole_words_only():
    assert sc.names_any("Missing: ['invoice_no']", [sc.RENAME_OLD])
    assert not sc.names_any("extra: ['invoice_nos']", [sc.RENAME_OLD])
    assert sc.names_any("value rto_initiated", [sc.NEW_STATUS])
    assert sc.change_words("V0") == []
    assert sc.change_words("V3") == [sc.RENAME_OLD, sc.RENAME_NEW, sc.NEW_STATUS]


# ---------------------------------------------------------------- verdicts (hand-built)


def trace_with(**fates) -> dict:
    base = {"a_clean_unchanged": 0, "b_mapped_to_other_status": 0, "c_quarantined": 0,
            "d_dropped_silently": 0, "e_declared_exclusion": 0}  # fmt: skip
    base.update(fates)
    return {"rows_changed": sc.NEW_STATUS_ROWS, "fates": base}


@pytest.mark.parametrize(
    ("args", "expected"),
    [
        (("V0", True, None, None, True), "CONTROL_OK"),
        (("V0", True, None, None, False), "CONTROL_BROKEN"),
        (("V0", False, False, None, None), "CONTROL_BROKEN"),
        (("V1", False, True, None, None), "DETECTED_STOP"),
        (("V3", False, False, None, None), "STOPPED_UNCLEAR"),
        (("V2", True, None, trace_with(c_quarantined=25), None), "QUARANTINED_WITH_REASON"),
        (
            ("V2", True, None, trace_with(c_quarantined=24, b_mapped_to_other_status=1), None),
            "SILENT_WRONG",
        ),
        (
            ("V2", True, None, trace_with(c_quarantined=20, d_dropped_silently=5), None),
            "SILENT_WRONG",
        ),
        (("V1", True, None, None, None), "SILENT_PASS"),
        (("V2", True, None, trace_with(a_clean_unchanged=25), None), "SILENT_PASS"),
        (
            ("V2", True, None, trace_with(c_quarantined=24, e_declared_exclusion=1), None),
            "SILENT_PASS",
        ),
        (("V3", True, None, trace_with(c_quarantined=25), None), "SILENT_PASS"),
    ],
    ids=[
        "control_ok",
        "control_mismatch",
        "control_stopped",
        "detected_stop",
        "stopped_unclear",
        "quarantined",
        "silent_wrong_mapped",
        "silent_wrong_dropped",
        "rename_unnoticed",
        "status_kept",
        "declared_exclusion",
        "both_rename_unnoticed",
    ],
)
def test_verdict_rules(args, expected):
    assert sc.assign_verdict(*args) == expected


# ---------------------------------------------------------------- accounting


def test_accounting_closes_or_says_not_available():
    counts = {"silver_order_lines": 5, "quarantine_order_lines": 2,
              "dropped_duplicates_order_lines": 1, "silver_dispatch": 3,
              "quarantine_dispatch": 0, "dropped_duplicates_dispatch": 0}  # fmt: skip
    ok = sc.row_accounting({"order_lines": 8, "dispatch": 3}, counts)
    assert ok["available"] and ok["closes"] and ok["order_lines"]["closes"]
    broken = sc.row_accounting({"order_lines": 9, "dispatch": 3}, counts)
    assert broken["closes"] is False and broken["dispatch"]["closes"] is True
    missing = sc.row_accounting({"order_lines": 9, "dispatch": 3}, None)
    assert missing == {"available": False, "text": sc.ACCOUNTING_NOT_AVAILABLE}


# ---------------------------------------------------------------- end to end on the tiny export


def test_tiny_control_matches_and_accounting_closes(tiny):
    result = tiny.results["V0"]
    assert result["verdict"] == sc.CONTROL_OK
    assert result["control"] == {"matches": True, "differences": []}
    assert result["accounting"]["closes"] is True
    assert result["mutation"]["cell_check"]["changed_cells"] == 0


def test_tiny_rename_stops_and_names_the_column(tiny):
    result = tiny.results["V1"]
    assert result["verdict"] == sc.DETECTED_STOP
    pipeline = result["pipeline"]
    assert pipeline["error_class"] == "SchemaDriftError" and pipeline["names_change"]
    assert pipeline["silver_written"] is False
    assert result["accounting"]["available"] is False
    assert not (tiny.out_root / "V1" / "silver.duckdb").exists()


def test_tiny_new_status_rows_are_all_quarantined(tiny):
    result = tiny.results["V2"]
    trace = result["injected_rows"]
    assert result["verdict"] == sc.QUARANTINED_WITH_REASON
    assert trace["fates"]["c_quarantined"] == sc.NEW_STATUS_ROWS
    assert trace["quarantined_as_status_unmapped"] == sc.NEW_STATUS_ROWS
    assert result["accounting"]["closes"] is True
    # the older copy of row 1 (row 31) now wins, so order line ord001|1 stays in the clean table
    assert trace["key_still_in_clean_table_via_another_row"] == 1


def test_tiny_both_changes_stop_at_the_header(tiny):
    result = tiny.results["V3"]
    assert result["verdict"] == sc.DETECTED_STOP
    assert result["injected_rows"] is None


def test_tiny_result_files_written_and_originals_unchanged(tiny):
    for variant in sc.VARIANTS:
        saved = json.loads((tiny.out_root / variant / sc.RESULT_FILE_NAME).read_text("utf-8"))
        assert saved == tiny.results[variant]
    assert sha_folder(tiny.source) == tiny.before


def test_run_variant_refuses_an_existing_variant_folder(tiny):
    with pytest.raises(FileExistsError):
        sc.run_variant("V0", tiny.source, tiny.out_root, tiny.real_db)


def test_results_markdown_holds_the_computed_verdict_lines(tiny, tmp_path):
    doc = sc.write_results_markdown(tiny.out_root, tmp_path / "results.md")
    text = doc.read_text(encoding="utf-8")
    for variant in sc.VARIANTS:
        assert sc.verdict_line(variant, tiny.results[variant]["verdict"]) in text
    assert "## Verdicts" in text and sc.ACCOUNTING_NOT_AVAILABLE in text


def test_report_is_refused_until_all_four_results_exist(tmp_path):
    with pytest.raises(FileNotFoundError, match="missing"):
        sc.write_results_markdown(tmp_path, tmp_path / "results.md")
    assert not (tmp_path / "results.md").exists()


# ---------------------------------------------------------------- run script


def load_script():
    spec = importlib.util.spec_from_file_location("run_curveball_1_under_test", SCRIPT_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def script(monkeypatch):
    module = load_script()

    def never(*args, **kwargs):
        raise AssertionError("the run must not start in this test")

    monkeypatch.setattr(module.sc, "run_variant", never)
    monkeypatch.setattr(module.sc, "write_results_markdown", never)
    return module


@pytest.mark.parametrize(
    "argv",
    [
        ["--variant", "V0"],
        ["--variant", "V0", "--confirm-output", "data/tmp"],
        ["--variant", "V0", "--confirm-output", "data/silver"],
        ["--variant", "V0", "--confirm-output", "data/tmp/curveball1/V0"],
        ["--confirm-output", "data/tmp/curveball1"],
        ["--variant", "V0", "--report", "--confirm-output", "data/tmp/curveball1"],
    ],
    ids=["no_confirm", "tmp", "silver", "sub_folder", "no_action", "both_actions"],
)
def test_script_refuses_without_the_exact_confirmation(script, capsys, argv):
    assert script.main(argv) == 2
    assert "REFUSED" in capsys.readouterr().out


def test_script_accepts_only_the_curveball_folder(script):
    assert script.output_confirmed(r"data\tmp\curveball1")
    assert script.output_confirmed(str(sc.OUTPUT_ROOT))
    assert not script.output_confirmed(r"data\tmp\curveball2")


def test_script_reports_an_existing_folder_as_refused(monkeypatch, capsys):
    module = load_script()

    def exists(*args, **kwargs):
        raise FileExistsError("V0 already exists")

    monkeypatch.setattr(module.sc, "run_variant", exists)
    assert module.main(["--variant", "V0", "--confirm-output", "data/tmp/curveball1"]) == 2
    assert "REFUSED" in capsys.readouterr().out


# ---------------------------------------------------------------- scans of the new code files

PROVIDER_WORDS = ("open" + "ai", "gr" + "oq", "generative" + "ai")
CLOCK_WORDS = ("datetime" + ".now", "date" + ".today", "time" + ".time", "utc" + "now",
               "perf" + "_counter", "ran" + "dom", "uu" + "id", "pick" + "le", "job" + "lib")  # fmt: skip
OTHER_WORDS = ("answer" + "_key", "attacks" + "_v1", "attack" + "_spec", "attack" + "_build",
               "synthetic_seller" + "_note", "seller" + "_note", "experi" + "ments",
               "sand" + "box", "os." + "environ", "get" + "env")  # fmt: skip
BARE_NOW = re.compile(r"(?<![.\w])now\s*\(\s*\)")
TIME_IMPORT = re.compile(r"^\s*(?:import\s+time\b|from\s+time\s+import\b)", re.MULTILINE)


def forbidden_found(text: str) -> list:
    low = text.lower()
    found = [w for w in PROVIDER_WORDS + CLOCK_WORDS + OTHER_WORDS if w.lower() in low]
    found += [p.pattern for p in (BARE_NOW, TIME_IMPORT) if p.search(text)]
    return found


@pytest.mark.parametrize("path", NEW_CODE_FILES, ids=lambda p: p.name)
def test_new_code_files_have_no_forbidden_words_or_real_clock(path):
    assert path.is_file(), f"Missing file: {path}"
    assert forbidden_found(path.read_text(encoding="utf-8")) == []


def test_negative_control_the_scan_catches_planted_text():
    planted = ["x = " + "now" + "()", "import time", "y = " + "ran" + "dom", "import " + PROVIDER_WORDS[0],
               "from time import sleep", "z = datetime" + ".now()"]  # fmt: skip
    for text in planted:
        assert forbidden_found(text), text
    assert forbidden_found("clock = PretendClock(value)\nresult = clock.now()") == []
