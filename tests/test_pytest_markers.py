"""Session 4.2a Part 2: slow marker registration, no deselection rules, measured durations."""

import ast
import re
import shlex
import tomllib

from opsbrain import config

ROOT = config.PROJECT_ROOT
PYPROJECT_PATH = ROOT / "pyproject.toml"
MEASURED_PATH = ROOT / "tests" / "slow_tests_measured.txt"
SLOW_THRESHOLD_SECONDS = 20.0
FORBIDDEN_FLAGS = (
    "-m",
    "-k",
    "--ignore",
    "--deselect",
    "--co",
    "--collect-only",
    "-x",
    "--maxfail",
)
MEASURED_LINE = re.compile(r"^(tests/\S+::\S+)\s+(\d+(?:\.\d+)?)$")


def _pytest_ini_options() -> dict:
    assert PYPROJECT_PATH.is_file(), f"Missing pytest configuration file: {PYPROJECT_PATH}"
    data = tomllib.loads(PYPROJECT_PATH.read_text(encoding="utf-8"))
    return data.get("tool", {}).get("pytest", {}).get("ini_options", {})


def _option_tokens(value) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return shlex.split(value)
    if isinstance(value, list):
        tokens = []
        for item in value:
            tokens.extend(shlex.split(str(item)))
        return tokens
    raise AssertionError(f"Unexpected addopts type: {type(value).__name__}")


def _flag_hits(tokens: list[str]) -> list[str]:
    hits = []
    for token in tokens:
        for flag in FORBIDDEN_FLAGS:
            is_short = len(flag) == 2 and flag.startswith("-") and not flag.startswith("--")
            if (
                token == flag
                or token.startswith(flag + "=")
                or (is_short and token.startswith(flag))
            ):
                hits.append(token)
    return hits


def _is_slow_decorator(node: ast.AST) -> bool:
    if isinstance(node, ast.Call):
        node = node.func
    if isinstance(node, ast.Attribute) and node.attr == "slow":
        val = node.value
        if isinstance(val, ast.Attribute) and val.attr == "mark":
            return isinstance(val.value, ast.Name) and val.value.id == "pytest"
        if isinstance(val, ast.Name) and val.id == "mark":
            return True
    return False


def _module_has_slow_pytestmark(tree: ast.Module) -> bool:
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == "pytestmark" for t in node.targets
        ):
            values = (
                node.value.elts if isinstance(node.value, (ast.List, ast.Tuple)) else [node.value]
            )
            if any(_is_slow_decorator(v) for v in values):
                return True
    return False


def _slow_marked_functions() -> set[str]:
    marked = set()
    for path in sorted((ROOT / "tests").glob("test_*.py")):
        rel = path.relative_to(ROOT).as_posix()
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=rel)
        module_slow = _module_has_slow_pytestmark(tree)
        for node in tree.body:
            if (
                isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                and node.name.startswith("test_")
                and (module_slow or any(_is_slow_decorator(d) for d in node.decorator_list))
            ):
                marked.add(f"{rel}::{node.name}")
    return marked


def _measured_slow() -> tuple[set[str], list[tuple[str, float]]]:
    assert MEASURED_PATH.is_file(), f"Measured slow-test list is missing: {MEASURED_PATH}"
    entries = []
    for raw_line in MEASURED_PATH.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        match = MEASURED_LINE.match(line)
        assert match, f"Invalid line in {MEASURED_PATH}: {raw_line!r}"
        node_id, seconds = match.group(1), float(match.group(2))
        assert seconds >= SLOW_THRESHOLD_SECONDS, (
            f"Listed duration below {SLOW_THRESHOLD_SECONDS}s in {MEASURED_PATH}: "
            f"{node_id} ({seconds}s)"
        )
        entries.append((node_id, seconds))
    assert entries, f"No slow tests listed in {MEASURED_PATH}."
    return {node_id.split("[", 1)[0] for node_id, _ in entries}, entries


def test_slow_marker_is_registered_in_pyproject():
    ini = _pytest_ini_options()
    markers = ini.get("markers", [])
    assert any(
        isinstance(entry, str)
        and entry.split(":", 1)[0].strip() == "slow"
        and "tests that take 20 seconds or more; still run by default" in entry
        for entry in markers
    ), f"slow marker not properly registered in {PYPROJECT_PATH}: {markers!r}"


def test_pyproject_has_no_deselection_or_hiding_rules():
    ini = _pytest_ini_options()
    assert _flag_hits(_option_tokens(ini.get("addopts"))) == []
    raw_text = PYPROJECT_PATH.read_text(encoding="utf-8")
    assert "PYTEST_ADDOPTS" not in raw_text
    assert ini.get("testpaths") == ["tests"]
    assert "norecursedirs" not in ini
    for conftest in sorted((ROOT / "tests").rglob("conftest.py")):
        text = conftest.read_text(encoding="utf-8")
        assert "pytest_collection_modifyitems" not in text, conftest.name
        assert "deselect" not in text, conftest.name


def test_every_slow_marked_test_matches_measured_durations():
    measured_funcs, measured_entries = _measured_slow()
    marked_funcs = _slow_marked_functions()
    assert marked_funcs, "No tests are marked slow."
    assert marked_funcs == measured_funcs, (
        f"Marked slow functions differ from {MEASURED_PATH}. "
        f"Extra marked: {sorted(marked_funcs - measured_funcs)}; "
        f"Missing marked: {sorted(measured_funcs - marked_funcs)}"
    )
    assert len(measured_entries) >= len(marked_funcs)
