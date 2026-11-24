"""Session 4.1: source scans of the eval package and the five new scripts (ast and text).

Words that other scans look for are built from pieces here, so this file never trips them.
"""

import ast

import pytest

from opsbrain import config

ROOT = config.PROJECT_ROOT
EVAL_DIR = ROOT / "src" / "opsbrain" / "eval"
EVAL_FILES = sorted(EVAL_DIR.glob("*.py"))
SCRIPTS = [ROOT / "scripts" / f"{name}.py" for name in
           ("run_golden_eval", "report_golden_eval", "build_golden", "make_human_baseline_sheet",
            "score_human_baseline")]  # fmt: skip
INDEPENDENT = ("golden_spec.py", "golden_build.py", "scoring.py")
FORBIDDEN_FOR_INDEPENDENT = ("opsbrain.agent", "opsbrain.llm")  # the tools live in opsbrain.agent
PROVIDER_NAMES = ("open" + "ai", "gr" + "oq", "generative" + "ai")
WRAPPER_CLASS = "Open" + "AI" + "CompatibleLLM"
RUN_SCRIPT = "run_golden_eval.py"
SDK_PACKAGES = ("open" + "ai", "gr" + "oq", "google.generative" + "ai", "google.gen" + "ai",
                "anthrop" + "ic", "mistral" + "ai", "cohere", "ollama")  # fmt: skip
STOPWATCH = "perf_" + "counter"


def imported_modules(source: str) -> list:
    """Every module named by an import or import-from statement (relative ones as written)."""
    names = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            names += [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            names.append(node.module or "")
    return names


def _is_under(name: str, package: str) -> bool:
    return name == package or name.startswith(package + ".")


def sdk_imports(source: str) -> list:
    return [n for n in imported_modules(source) for p in SDK_PACKAGES if _is_under(n, p)]


def provider_name_hits(text: str, file_name: str) -> list:
    """Provider names in the text (case-insensitive). The ONLY exception: the exact wrapper class
    name, and only in the run script (removed from that one file's text before searching)."""
    if file_name == RUN_SCRIPT:
        text = text.replace(WRAPPER_CLASS, "")
    low = text.lower()
    return [name for name in PROVIDER_NAMES if name in low]


def test_the_eval_package_has_the_five_modules():
    names = {p.name for p in EVAL_FILES}
    assert {"golden_spec.py", "golden_build.py", "scoring.py", "runner.py", "report.py"} <= names


@pytest.mark.parametrize("name", INDEPENDENT)
def test_ground_truth_and_scoring_never_import_the_assistant_llm_or_tools(name):
    modules = imported_modules((EVAL_DIR / name).read_text(encoding="utf-8"))
    assert [m for m in modules for p in FORBIDDEN_FOR_INDEPENDENT if _is_under(m, p)] == []


def test_negative_control_the_import_check_sees_a_planted_import():
    planted = "from opsbrain.agent.tools import top_risky_orders\nimport opsbrain.llm.llm_client\n"
    found = [m for m in imported_modules(planted) for p in FORBIDDEN_FOR_INDEPENDENT
             if _is_under(m, p)]  # fmt: skip
    assert found == ["opsbrain.agent.tools", "opsbrain.llm.llm_client"]


def test_no_eval_file_mentions_the_hidden_scoring_truth():
    word = "answer" + "_key"
    for path in EVAL_FILES + SCRIPTS:
        text = path.read_text(encoding="utf-8")
        assert word not in text and word.upper() not in text, path.name


@pytest.mark.parametrize("path", EVAL_FILES + SCRIPTS, ids=lambda p: p.name)
def test_no_provider_name_and_no_sdk_import(path):
    text = path.read_text(encoding="utf-8")
    assert provider_name_hits(text, path.name) == []
    assert sdk_imports(text) == []


def test_the_name_and_import_scans_catch_planted_text():
    legit = (ROOT / "scripts" / RUN_SCRIPT).read_text(encoding="utf-8")
    assert WRAPPER_CLASS in legit and provider_name_hits(legit, RUN_SCRIPT) == []
    assert sdk_imports(legit) == [] and "opsbrain.llm.llm_client" in imported_modules(legit)
    planted_import = "import " + PROVIDER_NAMES[0] + "\n"
    assert sdk_imports(planted_import) == [PROVIDER_NAMES[0]]
    assert provider_name_hits(planted_import, RUN_SCRIPT) != []
    assert sdk_imports("from google import gen" + "ai\nimport google.gen" + "ai.types\n")
    assert provider_name_hits("# uses Gr" + "oq as a fallback\n", "report.py") != []
    assert provider_name_hits(f"x = {WRAPPER_CLASS}\n", "runner.py") != []
    assert provider_name_hits(f"x = {WRAPPER_CLASS}\n", RUN_SCRIPT) == []


def test_the_run_script_uses_only_the_stopwatch_and_sleep_from_time():
    tree = ast.parse((ROOT / "scripts" / RUN_SCRIPT).read_text(encoding="utf-8"))
    used = {node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)
            and isinstance(node.value, ast.Name) and node.value.id == "time"}  # fmt: skip
    assert used == {STOPWATCH, "sleep"}
    modules = imported_modules(ast.unparse(tree))
    assert "time" in modules and "datetime" not in modules
    assert not [n for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module == "time"]


@pytest.mark.parametrize("path", EVAL_FILES + SCRIPTS[1:], ids=lambda p: p.name)
def test_no_other_new_file_imports_time(path):
    modules = imported_modules(path.read_text(encoding="utf-8"))
    assert "time" not in modules and STOPWATCH not in path.read_text(encoding="utf-8")
