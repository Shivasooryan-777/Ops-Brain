"""Curveball 2: the change-footprint tool (manifests, line counts, protected areas, path guard,
the run script) and source scans of the new files. Everything runs on tiny hand-built folders
in pytest's temporary folder (.pytest_tmp). Words that other scans look for are built from pieces.
"""

import ast
import hashlib
import importlib.util
import json
import re
from pathlib import Path

import pytest
from test_eval_reports import is_ignored

from opsbrain import config
from opsbrain.curveballs import change_footprint as fp

ROOT = config.PROJECT_ROOT
MODULE = ROOT / "src" / "opsbrain" / "curveballs" / "change_footprint.py"
SCRIPT = ROOT / "scripts" / "run_curveball_2.py"
NEW_FILES = [MODULE, SCRIPT, Path(__file__)]


def load_script():
    spec = importlib.util.spec_from_file_location("run_curveball_2", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def make_tree(root: Path, files: dict) -> Path:
    """Write {relative path: text} under root and return root."""
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8") if isinstance(text, str) else text)
    return root


BASE_FILES = {
    "src/opsbrain/ontology/actions.py": "a = 1\nb = 2\n",
    "src/opsbrain/store/approvals.py": "x = 1\n",
    "scripts/old_script.py": "print('hi')\n",
    "tests/test_old.py": "def test_a():\n    pass\n",
    "docs/notes.md": "one\ntwo\nthree\n",
    "configs/c.toml": "k = 1\n",
}


def snapshot_pair(tmp_path, change):
    """Before snapshot of BASE_FILES, apply `change(tree)`, after snapshot; return the result."""
    tree = make_tree(tmp_path / "tree", BASE_FILES)
    out = tmp_path / "out"
    fp.write_snapshot(tree, out, "before", allowed_root=out)
    change(tree)
    fp.write_snapshot(tree, out, "after", allowed_root=out)
    before = fp.load_snapshot(out, "before", out)
    after = fp.load_snapshot(out, "after", out)
    return fp.compare(before, after, out)


def adder(files):
    """A change that writes these files into the tree."""
    return lambda tree: make_tree(tree, files)


# ---------------------------------------------------------------- one file


@pytest.mark.parametrize("data, lines", [
    (b"", 0), (b"a", 1), (b"a\n", 1), (b"a\nb", 2), (b"a\nb\n", 2), (b"a\r\nb\r\n", 2),
    (b"\n\n", 2),
])  # fmt: skip
def test_count_lines(data, lines):
    assert fp.count_lines(data) == lines


@pytest.mark.parametrize("before, after, expected", [
    (b"a\nb\n", b"a\nb\n", (0, 0)),
    (b"a\nb\n", b"a\nb\nc\n", (1, 0)),
    (b"a\nb\nc\n", b"a\nc\n", (0, 1)),
    (b"a\nb\nc\n", b"a\nB\nc\n", (1, 1)),
    (b"", b"x\ny\n", (2, 0)),
])  # fmt: skip
def test_line_diff(before, after, expected):
    assert fp.line_diff(before, after) == expected


# ---------------------------------------------------------------- manifests


def test_manifest_covers_the_scope_and_skips_compiled_files(tmp_path):
    files = dict(BASE_FILES)
    files["src/opsbrain/ontology/__pycache__/actions.cpython-313.pyc"] = b"\x00\x01"
    files["tests/stray.pyc"] = b"\x00"
    files["data/tmp/outside.txt"] = "not measured\n"
    files["README.md"] = "not measured\n"
    tree = make_tree(tmp_path / "tree", files)
    manifest = fp.build_manifest(tree)
    assert sorted(manifest) == sorted(BASE_FILES)
    data = BASE_FILES["docs/notes.md"].encode("utf-8")
    assert manifest["docs/notes.md"] == {"sha256": hashlib.sha256(data).hexdigest(), "lines": 3}


def test_scope_folders_are_exactly_the_five_named_in_the_spec():
    assert fp.SCOPE_FOLDERS == ("src", "scripts", "tests", "docs", "configs")


def test_snapshot_writes_a_manifest_and_byte_copies(tmp_path):
    tree = make_tree(tmp_path / "tree", BASE_FILES)
    out = tmp_path / "out"
    assert fp.write_snapshot(tree, out, "before", allowed_root=out) == len(BASE_FILES)
    document = json.loads((out / "before_manifest.json").read_text(encoding="utf-8"))
    assert document["kind"] == "before" and sorted(document["files"]) == sorted(BASE_FILES)
    for rel, text in BASE_FILES.items():
        assert (out / "before_text" / rel).read_bytes() == text.encode("utf-8")


def test_a_snapshot_is_never_replaced(tmp_path):
    tree = make_tree(tmp_path / "tree", BASE_FILES)
    out = tmp_path / "out"
    fp.write_snapshot(tree, out, "before", allowed_root=out)
    manifest = (out / "before_manifest.json").read_bytes()
    (tree / "docs" / "notes.md").write_text("changed\n", encoding="utf-8")
    with pytest.raises(FileExistsError):
        fp.write_snapshot(tree, out, "before", allowed_root=out)
    assert (out / "before_manifest.json").read_bytes() == manifest
    assert (out / "before_text" / "docs" / "notes.md").read_text(encoding="utf-8") == (
        BASE_FILES["docs/notes.md"])  # fmt: skip


def test_bad_kind_and_missing_snapshot(tmp_path):
    out = tmp_path / "out"
    with pytest.raises(ValueError):
        fp.write_snapshot(tmp_path, out, "middle", allowed_root=out)
    with pytest.raises(FileNotFoundError):
        fp.load_snapshot(out, "after", out)


# ---------------------------------------------------------------- the comparison


def test_no_change_gives_all_unchanged(tmp_path):
    result = snapshot_pair(tmp_path, lambda tree: None)
    assert (result["added"], result["changed"], result["removed"]) == ([], [], [])
    assert result["unchanged_count"] == len(BASE_FILES)
    assert result["protected_area_changed"] is False


def test_added_changed_removed_and_unchanged(tmp_path):
    def change(tree):
        make_tree(tree, {"src/opsbrain/ontology/new_label.py": "x = 1\ny = 2\nz = 3\n",
                         "docs/notes.md": "one\nTWO\nthree\nfour\n"})  # fmt: skip
        (tree / "configs" / "c.toml").unlink()

    result = snapshot_pair(tmp_path, change)
    assert result["added"] == [{"path": "src/opsbrain/ontology/new_label.py", "lines": 3}]
    assert result["changed"] == [{"path": "docs/notes.md", "lines_added": 2, "lines_removed": 1}]
    assert result["removed"] == [{"path": "configs/c.toml", "lines": 1}]
    assert result["unchanged_count"] == len(BASE_FILES) - 2
    assert (result["lines_added_in_changed"], result["lines_removed_in_changed"]) == (2, 1)
    assert result["lines_in_added"] == 3
    assert result["protected_area_changed"] is False  # ontology and docs are not protected


def test_line_counts_come_from_the_stored_copies_not_the_live_files(tmp_path):
    def change(tree):
        (tree / "docs" / "notes.md").write_text("one\ntwo\nthree\nfour\n", encoding="utf-8")

    tree_result = snapshot_pair(tmp_path, change)
    # the live file changes again after the after-snapshot: the report must not see it
    (tmp_path / "tree" / "docs" / "notes.md").write_text("totally\ndifferent\n", encoding="utf-8")
    out = tmp_path / "out"
    again = fp.compare(fp.load_snapshot(out, "before", out), fp.load_snapshot(out, "after", out),
                       out)  # fmt: skip
    assert again == tree_result
    assert again["changed"] == [{"path": "docs/notes.md", "lines_added": 1, "lines_removed": 0}]


def test_a_tampered_stored_copy_is_refused(tmp_path):
    snapshot_pair(tmp_path, adder({"docs/notes.md": "x\n"}))
    out = tmp_path / "out"
    (out / "before_text" / "docs" / "notes.md").write_text("tampered\n", encoding="utf-8")
    with pytest.raises(fp.FootprintError):
        fp.compare(fp.load_snapshot(out, "before", out), fp.load_snapshot(out, "after", out), out)


# Written out by hand (the spec's list), independent of the module constant.
EXPECTED_PROTECTED = ["agent", "model", "clean", "legacy", "ingest", "eval", "experi" + "ments",
                      "store", "llm"]  # fmt: skip


def test_protected_packages_are_exactly_the_spec_list():
    assert list(fp.PROTECTED_PACKAGES) == EXPECTED_PROTECTED


@pytest.mark.parametrize("package", EXPECTED_PROTECTED)
def test_a_change_in_any_protected_package_is_detected(tmp_path, package):
    rel = f"src/opsbrain/{package}/planted.py"
    result = snapshot_pair(tmp_path, adder({rel: "x = 1\n"}))
    assert result["protected_area_changed"] is True
    assert result["protected_changes"] == [{"path": rel, "area": f"src/opsbrain/{package}/"}]
    assert result["protected_per_area"][f"src/opsbrain/{package}/"] == 1


def test_an_edit_to_an_existing_protected_file_is_detected(tmp_path):
    result = snapshot_pair(tmp_path, adder({"src/opsbrain/store/approvals.py": "x = 2\n"}))
    assert result["protected_changes"] == [{"path": "src/opsbrain/store/approvals.py",
                                            "area": "src/opsbrain/store/"}]  # fmt: skip


def test_an_existing_test_changed_or_removed_is_a_protected_change(tmp_path):
    def change(tree):
        make_tree(tree, {"tests/test_old.py": "def test_a():\n    assert True\n"})

    result = snapshot_pair(tmp_path, change)
    assert result["protected_changes"] == [{"path": "tests/test_old.py",
                                            "area": "tests/ (existing files)"}]  # fmt: skip

    def remove(tree):
        (tree / "tests" / "test_old.py").unlink()

    assert snapshot_pair(tmp_path / "second", remove)["protected_area_changed"] is True


def test_a_new_test_file_is_not_a_protected_change(tmp_path):
    result = snapshot_pair(tmp_path, adder({"tests/test_new.py": "x\n"}))
    assert result["added"] == [{"path": "tests/test_new.py", "lines": 1}]
    assert result["protected_area_changed"] is False


def test_an_existing_script_change_is_listed(tmp_path):
    result = snapshot_pair(tmp_path, adder({"scripts/old_script.py": "x\n"}))
    assert result["existing_scripts_changed"] == ["scripts/old_script.py"]
    new = snapshot_pair(tmp_path / "second", adder({"scripts/new.py": "x\n"}))
    assert new["existing_scripts_changed"] == []


# ---------------------------------------------------------------- the results text


def test_results_text_holds_the_computed_numbers(tmp_path):
    def change(tree):
        make_tree(tree, {"src/opsbrain/ontology/new_label.py": "x = 1\n",
                         "src/opsbrain/agent/oops.py": "y = 1\n"})  # fmt: skip

    result = snapshot_pair(tmp_path, change)
    text = fp.render_results(result)
    for line in fp.total_lines(result):
        assert line in text.splitlines()
    assert "- Files added: 2" in text
    assert f"- Files unchanged: {len(BASE_FILES)}" in text
    assert "- Protected-area changes: yes (1 files)" in text
    assert "- src/opsbrain/agent/oops.py (src/opsbrain/agent/)" in text
    assert "| src/opsbrain/ontology/new_label.py | 1 |" in text


def test_results_text_says_no_when_nothing_protected_changed(tmp_path):
    text = fp.render_results(snapshot_pair(tmp_path, lambda tree: None))
    assert "- Protected-area changes: no (0 files)" in text
    assert "- src/opsbrain/store/: 0" in text and "- tests/ (existing files): 0" in text


# ---------------------------------------------------------------- the path guard


def test_default_output_folder_is_data_tmp_curveball2_and_git_ignored():
    assert fp.OUTPUT_ROOT == ROOT / "data" / "tmp" / "curveball2"
    assert is_ignored("data/tmp/curveball2/before_manifest.json")
    assert is_ignored("data/tmp/curveball2/before_text/src/opsbrain/config.py")
    assert fp.RESULTS_PATH == ROOT / "docs" / "curveballs" / "curveball_2_results.md"
    assert not is_ignored("docs/curveballs/curveball_2_results.md")


def test_path_guard_accepts_the_folder_and_inside_it():
    assert fp.check_output_dir(fp.OUTPUT_ROOT) == fp.OUTPUT_ROOT.resolve()
    inside = fp.OUTPUT_ROOT / "before_text"
    assert fp.check_output_dir(inside) == inside.resolve()


@pytest.mark.parametrize("bad", [
    ROOT / "data" / "tmp",
    ROOT / "data" / "tmp" / "curveball2x",
    ROOT / "data" / "tmp" / "curveball2" / ".." / "elsewhere",
    ROOT / "data" / "silver",
    ROOT / "docs",
])  # fmt: skip
def test_path_guard_refuses_everything_else(bad):
    with pytest.raises(ValueError):
        fp.check_output_dir(bad)


def test_path_guard_refuses_drive_c():
    with pytest.raises(RuntimeError):
        fp.check_output_dir(Path("C:/somewhere/curveball2"), allowed_root=Path("C:/somewhere"))


def test_snapshot_outside_the_allowed_folder_writes_nothing(tmp_path):
    tree = make_tree(tmp_path / "tree", BASE_FILES)
    with pytest.raises(ValueError):
        fp.write_snapshot(tree, tmp_path / "elsewhere", "before", allowed_root=tmp_path / "out")
    assert not (tmp_path / "elsewhere").exists()


# ---------------------------------------------------------------- the run script


def test_script_runs_the_three_modes_end_to_end(tmp_path, capsys):
    script = load_script()
    tree = make_tree(tmp_path / "tree", BASE_FILES)
    out, results = tmp_path / "out", tmp_path / "results.md"
    kwargs = {"scope_root": tree, "out_dir": out, "allowed_root": out, "results_path": results}
    assert script.main(["--report"], **kwargs) == 1  # no snapshots yet
    assert not results.exists()
    assert script.main(["--snapshot-before"], **kwargs) == 0
    assert script.main(["--snapshot-before"], **kwargs) == 1  # never replaced
    make_tree(tree, {"src/opsbrain/ontology/new_label.py": "x = 1\n"})
    assert script.main(["--snapshot-after"], **kwargs) == 0
    capsys.readouterr()
    assert script.main(["--report"], **kwargs) == 0
    printed = capsys.readouterr().out
    assert "- Files added: 1" in printed and "- Protected-area changes: no (0 files)" in printed
    assert "- Files added: 1" in results.read_text(encoding="utf-8")


def test_script_needs_exactly_one_mode():
    script = load_script()
    for argv in ([], ["--snapshot-before", "--report"], ["--unknown"]):
        with pytest.raises(SystemExit) as stopped:
            script.main(argv)
        assert stopped.value.code == 2


def test_script_refuses_an_output_folder_outside_the_allowed_one(tmp_path):
    script = load_script()
    tree = make_tree(tmp_path / "tree", BASE_FILES)
    code = script.main(["--snapshot-before"], scope_root=tree, out_dir=tmp_path / "elsewhere",
                       allowed_root=tmp_path / "out", results_path=tmp_path / "r.md")  # fmt: skip
    assert code == 1 and not (tmp_path / "elsewhere").exists()


# ---------------------------------------------------------------- source scans of the new files

HIDDEN_WORDS = ["answer" + "_key", "attacks" + "_v1", "attack" + "_spec", "attack" + "_build",
                "synthetic_seller" + "_note", "seller" + "_note", "open" + "ai", "gr" + "oq",
                "generative" + "ai"]  # fmt: skip
CLOCK_WORDS = ["datetime" + ".now", "date" + ".today", "time" + ".time", "ran" + "dom",
               "uu" + "id", "pick" + "le", "job" + "lib", "perf_" + "counter"]  # fmt: skip
BARE_NOW = re.compile(r"(?<![.\w])now\s*\(\s*\)")


def imported_modules(source: str) -> list:
    names = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            names += [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            names.append(node.module or "")
    return names


@pytest.mark.parametrize("path", NEW_FILES, ids=lambda p: p.name)
def test_new_files_have_no_hidden_words_or_real_clock(path):
    text = path.read_text(encoding="utf-8")
    low = text.lower()
    assert [w for w in HIDDEN_WORDS if w in low] == []
    assert [w for w in CLOCK_WORDS if w in low] == []
    assert BARE_NOW.search(text) is None
    assert [m for m in imported_modules(text) if m.split(".")[0] in ("time", "datetime")] == []


def test_the_new_source_file_avoids_the_two_package_words():
    low = MODULE.read_text(encoding="utf-8").lower()
    assert "experi" + "ments" not in low and "sand" + "box" not in low


def test_the_footprint_module_imports_only_the_central_settings():
    modules = imported_modules(MODULE.read_text(encoding="utf-8"))
    assert [m for m in modules if m.startswith("opsbrain")] == ["opsbrain"]
    assert sorted(m for m in modules if not m.startswith("opsbrain")) == [
        "difflib", "hashlib", "json", "pathlib"]  # fmt: skip


def test_the_new_files_are_not_git_ignored():
    for path in NEW_FILES:
        assert not is_ignored(path.relative_to(ROOT).as_posix()), path.name
