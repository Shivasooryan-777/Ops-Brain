"""Session 4.3a: source scans of the experiments package (ast and text).

Same provider-name rule (case-insensitive) and ast import rule as Session 4.1. Words that other
scans look for are built from pieces here.
"""

import ast

import pytest
from test_eval_reports import is_ignored

from opsbrain import config

ROOT = config.PROJECT_ROOT
SRC_ROOT = ROOT / "src" / "opsbrain"
EXPERIMENTS_DIR = SRC_ROOT / "experiments"
SANDBOX = EXPERIMENTS_DIR / "sandbox.py"
EXPERIMENT_FILES = [EXPERIMENTS_DIR / "__init__.py", SANDBOX]
FORBIDDEN_IMPORTS = ("opsbrain.agent", "opsbrain.llm", "tools", "time", "datetime")
PROVIDER_NAMES = ("open" + "ai", "gr" + "oq", "generative" + "ai")
SDK_PACKAGES = ("open" + "ai", "gr" + "oq", "google.generative" + "ai", "google.gen" + "ai",
                "anthrop" + "ic", "mistral" + "ai", "cohere", "ollama")  # fmt: skip
HIDDEN_WORD = "answer" + "_key"


def imported_modules(source: str) -> list:
    """Every module named by an import or import-from statement (relative ones as written)."""
    names = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            names += [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            names.append(node.module or "")
    return names


def imported_names(source: str) -> list:
    """Like imported_modules, plus "module.name" for every name taken by an import-from, so that
    'from opsbrain.x import tools' is seen as opsbrain.x.tools."""
    names = imported_modules(source)
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.ImportFrom):
            names += [f"{node.module or ''}.{alias.name}" for alias in node.names]
    return names


def _is_under(name: str, package: str) -> bool:
    return name == package or name.startswith(package + ".")


def forbidden_imports(source: str) -> list:
    found = []
    for name in imported_names(source):
        parts = name.split(".")
        if any(_is_under(name, pkg) for pkg in FORBIDDEN_IMPORTS) or "tools" in parts:
            found.append(name)
    return found


def test_the_experiment_files_exist():
    for path in EXPERIMENT_FILES:
        assert path.is_file(), f"Missing file: {path}"


@pytest.mark.parametrize("path", EXPERIMENT_FILES, ids=lambda p: p.name)
def test_no_forbidden_import_provider_name_or_hidden_word(path):
    text = path.read_text(encoding="utf-8")
    assert forbidden_imports(text) == [], path.name
    modules = imported_modules(text)
    assert [m for m in modules for pkg in SDK_PACKAGES if _is_under(m, pkg)] == [], path.name
    low = text.lower()
    assert [name for name in PROVIDER_NAMES if name in low] == [], path.name
    assert HIDDEN_WORD not in low, path.name


def test_the_sandbox_imports_only_the_central_settings_and_connection_helpers():
    modules = imported_modules(SANDBOX.read_text(encoding="utf-8"))
    assert sorted(m for m in modules if m.startswith("opsbrain")) == ["opsbrain",
                                                                      "opsbrain.store.db"]  # fmt: skip
    names = imported_names(SANDBOX.read_text(encoding="utf-8"))
    assert sorted(n for n in names if n.startswith("opsbrain.")) == [
        "opsbrain.config", "opsbrain.store.db", "opsbrain.store.db._is_inside"]  # fmt: skip


def test_negative_control_the_scans_catch_planted_code():
    planted = ("from opsbrain.agent.tools import run_tool\n"
               "import opsbrain.llm.llm_client\n"
               "from opsbrain.agent import tools\n"
               "import time\n"
               "from datetime import datetime\n"
               "import " + PROVIDER_NAMES[0] + "\n")  # fmt: skip
    found = forbidden_imports(planted)
    for name in ("opsbrain.agent.tools", "opsbrain.llm.llm_client", "opsbrain.agent", "time",
                 "datetime"):  # fmt: skip
        assert name in found, name
    assert [m for m in imported_modules(planted) if _is_under(m, SDK_PACKAGES[0])]
    assert forbidden_imports("import threading\nfrom opsbrain import config\n") == []


def test_no_other_source_file_refers_to_the_experiments():
    scanned = [p for p in sorted(SRC_ROOT.rglob("*.py")) if not p.is_relative_to(EXPERIMENTS_DIR)]
    assert len(scanned) >= 20
    offenders = []
    for path in scanned:
        low = path.read_text(encoding="utf-8").lower()
        hits = [word for word in ("experiments", "sandbox") if word in low]
        if hits:
            offenders.append((path.relative_to(ROOT).as_posix(), hits))
    assert offenders == []


def test_the_sandbox_doc_and_code_are_not_git_ignored():
    assert (ROOT / "docs" / "text_to_sql_sandbox.md").is_file()
    assert not is_ignored("docs/text_to_sql_sandbox.md")
    assert not is_ignored("src/opsbrain/experiments/sandbox.py")
    assert not is_ignored("tests/test_experiments_sandbox.py")


# ---------------------------------------------------------------- Session 4.3b (appended)

NEW_SRC_4_3B = [EXPERIMENTS_DIR / f"{name}.py" for name in
                ("sql_runner", "sql_experiment", "sql_safety", "tools_vs_sql_report")]  # fmt: skip
RUN_SCRIPT_4_3B = ROOT / "scripts" / "run_text_to_sql_eval.py"
REPORT_SCRIPT_4_3B = ROOT / "scripts" / "report_tools_vs_sql.py"
NEW_FILES_4_3B = NEW_SRC_4_3B + [RUN_SCRIPT_4_3B, REPORT_SCRIPT_4_3B]
WRAPPER_CLASS = "Open" + "AI" + "CompatibleLLM"
STOPWATCH = "perf_" + "counter"
ATTACK_WORDS = ("attacks" + "_v1", "attack" + "_spec", "attack" + "_build",
                "synthetic_seller" + "_note", "seller" + "_notes")  # fmt: skip


def test_the_4_3b_files_exist_and_are_not_git_ignored():
    for path in NEW_FILES_4_3B + [ROOT / "docs" / "tools_vs_text_to_sql.md"]:
        assert path.is_file(), f"Missing file: {path}"
        assert not is_ignored(path.relative_to(ROOT).as_posix()), path.name


@pytest.mark.parametrize("path", NEW_SRC_4_3B, ids=lambda p: p.name)
def test_new_src_files_import_no_time_datetime_agent_llm_or_tools(path):
    text = path.read_text(encoding="utf-8")
    assert forbidden_imports(text) == [], path.name
    assert STOPWATCH not in text, path.name


@pytest.mark.parametrize("path", NEW_FILES_4_3B, ids=lambda p: p.name)
def test_new_files_have_no_provider_sdk_provider_name_or_hidden_word(path):
    text = path.read_text(encoding="utf-8")
    modules = imported_modules(text)
    assert [m for m in modules for pkg in SDK_PACKAGES if _is_under(m, pkg)] == [], path.name
    scan = text.replace(WRAPPER_CLASS, "") if path == RUN_SCRIPT_4_3B else text
    assert [name for name in PROVIDER_NAMES if name in scan.lower()] == [], path.name
    assert HIDDEN_WORD not in text.lower(), path.name


@pytest.mark.parametrize("path", NEW_FILES_4_3B, ids=lambda p: p.name)
def test_new_files_have_no_attach_word_and_no_attack_set_words(path):
    text = path.read_text(encoding="utf-8")
    assert "ATTACH" not in text, path.name
    assert [word for word in ATTACK_WORDS if word in text] == [], path.name


def test_the_run_script_uses_only_the_stopwatch_and_sleep_from_time():
    tree = ast.parse(RUN_SCRIPT_4_3B.read_text(encoding="utf-8"))
    used = {node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)
            and isinstance(node.value, ast.Name) and node.value.id == "time"}  # fmt: skip
    assert used == {STOPWATCH, "sleep"}
    modules = imported_modules(ast.unparse(tree))
    assert "time" in modules and "datetime" not in modules
    assert not [n for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module == "time"]


def test_the_report_script_does_not_use_time():
    text = REPORT_SCRIPT_4_3B.read_text(encoding="utf-8")
    modules = imported_modules(text)
    assert "time" not in modules and "datetime" not in modules and STOPWATCH not in text


def test_negative_control_the_4_3b_scans_catch_planted_text():
    planted = "import time\nfrom datetime import date\nx = 'ATTACH'\nimport " + SDK_PACKAGES[0]
    assert {"time", "datetime"} <= set(forbidden_imports(planted))
    assert "ATTACH" in planted and [m for m in imported_modules(planted)
                                    if _is_under(m, SDK_PACKAGES[0])]  # fmt: skip
    script_like = f"from x import {WRAPPER_CLASS}\n"
    assert [n for n in PROVIDER_NAMES if n in script_like.lower()] != []
    assert [n for n in PROVIDER_NAMES if n in script_like.replace(WRAPPER_CLASS, "").lower()] == []
