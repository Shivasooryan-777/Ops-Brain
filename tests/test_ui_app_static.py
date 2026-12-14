"""Session 5.2: static checks of the Streamlit screen. CI-safe: reads source and settings text
only. Streamlit is NEVER imported here (nor is the page or the run script).
"""

import ast
import re
import tomllib

import pytest
from test_clock import find_clock_offenders
from test_eval_reports import is_ignored

from opsbrain import config
from opsbrain.ui import service

ROOT = config.PROJECT_ROOT
APP = ROOT / "src" / "opsbrain" / "ui" / "app.py"
RUN_APP = ROOT / "scripts" / "run_app.py"
STREAMLIT_CONFIG = ROOT / ".streamlit" / "config.toml"
DOC = ROOT / "docs" / "ui_app.md"
STATIC_TEST = ROOT / "tests" / "test_ui_app_static.py"
LOCAL_TEST = ROOT / "tests" / "test_ui_app_local.py"
NEW_FILES = [APP, RUN_APP, STREAMLIT_CONFIG, DOC, STATIC_TEST, LOCAL_TEST]
PYTHON_FILES = [APP, RUN_APP, STATIC_TEST, LOCAL_TEST]
APP_IMPORTS = {"streamlit", "opsbrain.config", "opsbrain.ui.service"}
SERVICE_FUNCTIONS = {"risk_table", "approval_queue", "approve", "reject", "audit_view",
                     "new_chat_session", "chat_turn"}  # fmt: skip
# Words built from pieces so that this file does not match itself.
FORBIDDEN_WORDS = ("attacks" + "_v1", "attack" + "_spec", "attack" + "_build",
                   "synthetic_seller" + "_note", "seller" + "_notes", "answer" + "_key")  # fmt: skip
PROVIDER_NAMES = ("open" + "ai", "gr" + "oq", "generative" + "ai")
WRAPPER_CLASS = "Open" + "AI" + "CompatibleLLM"
SRC_ONLY_WORDS = ("experi" + "ments", "sand" + "box")
UNSAFE_HTML = "unsafe_allow" + "_html"
CACHE_WORDS = ("cache" + "_data", "cache" + "_resource", "st.cache", "experimental" + "_memo",
               "experimental" + "_singleton", "lru" + "_cache", "functools")  # fmt: skip
SERVER_START_WORDS = ("subprocess", "Popen", "os.system", "os.exec", "streamlit.web",
                      "bootstrap.run", "web.cli")  # fmt: skip
DOTENV_CALL = "load_" + "dotenv"
BANNED_MODULES = {"time", "date" + "time", "ran" + "dom", "uu" + "id", "pick" + "le", "job" + "lib"}


def imported_names(path) -> set:
    """Every imported module, and module.name for each from-import."""
    names = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            names.update(f"{node.module}.{alias.name}" for alias in node.names)
    return names


def imports_streamlit(names) -> bool:
    return any(name == "streamlit" or name.startswith("streamlit.") for name in names)


def constant(path, name):
    """The literal value assigned to a module-level name."""
    for node in ast.parse(path.read_text(encoding="utf-8")).body:
        if isinstance(node, ast.Assign) and [t.id for t in node.targets] == [name]:
            return ast.literal_eval(node.value)
    raise AssertionError(f"{name} not found in {path.name}")


def app_text() -> str:
    return APP.read_text(encoding="utf-8")


# ---------------------------------------------------------------- files and settings


def test_the_new_files_exist_and_are_not_git_ignored():
    for path in NEW_FILES:
        assert path.is_file(), f"Missing file: {path}"
        assert not is_ignored(path.relative_to(ROOT).as_posix()), path.name


def test_the_streamlit_config_is_local_only_headless_and_quiet():
    settings = tomllib.loads(STREAMLIT_CONFIG.read_text(encoding="utf-8"))
    assert settings["browser"]["gatherUsageStats"] is False
    assert settings["server"]["headless"] is True
    assert settings["server"]["address"] == "127.0.0.1"
    assert settings["client"]["showErrorDetails"] == "none"
    text = STREAMLIT_CONFIG.read_text(encoding="utf-8")
    assert "enableCORS" not in text and "enableXsrfProtection" not in text


# ---------------------------------------------------------------- the page


def test_the_page_imports_only_streamlit_the_settings_and_the_service():
    assert imported_names(APP) == APP_IMPORTS


def test_the_page_calls_only_service_functions_and_runs_no_sql():
    called = set(re.findall(r"\bsvc\.(\w+)\(", app_text()))
    assert called == SERVICE_FUNCTIONS
    assert called <= {name for name in dir(service) if not name.startswith("_")}
    assert ".execute(" not in app_text() and "sqlite" not in app_text().lower()


def test_the_risk_table_call_sits_behind_the_run_button():
    lines = app_text().splitlines()
    calls = [i for i, line in enumerate(lines) if "risk_table(" in line and "svc." in line]
    assert len(calls) == 1
    branch = [line for line in lines[: calls[0]] if line.strip().startswith("if ")][-1]
    assert 'button("Run"' in branch
    assert "st.spinner(SPINNER_TEXT)" in "\n".join(lines[calls[0] - 2 : calls[0]])
    assert constant(APP, "SPINNER_TEXT") == "Scoring live orders, about 30 seconds"


def test_the_row_choices_never_pass_the_tool_limit():
    choices = constant(APP, "RISK_N_CHOICES")
    assert choices == (5, 10, 25, 50) and max(choices) <= config.TOOL_MAX_ROWS
    assert max(constant(APP, "AUDIT_N_CHOICES")) <= config.TOOL_MAX_ROWS


def test_the_page_has_no_raw_html_no_cache_decorator_and_no_raw_dict_output():
    text = app_text()
    assert UNSAFE_HTML not in text
    assert [word for word in CACHE_WORDS if word in text] == []
    for call in ("st.write(", "st.json(", "st.markdown(", "st.html(", "components"):
        assert call not in text, call


def test_the_page_reads_no_environment_and_imports_no_network_library():
    text = app_text()
    for word in ("os.environ", "getenv", ".env", DOTENV_CALL, "requests", "socket", "urllib"):
        assert word not in text, word


# ---------------------------------------------------------------- the run script


def test_the_run_script_starts_no_server_and_imports_no_streamlit():
    text = RUN_APP.read_text(encoding="utf-8")
    assert [word for word in SERVER_START_WORDS if word in text] == []
    assert not imports_streamlit(imported_names(RUN_APP))
    assert DOTENV_CALL not in text and "load_env_file()" in text  # the smoke script's loader


def test_the_run_script_reaches_the_model_only_through_the_wrapper():
    names = imported_names(RUN_APP)
    assert "opsbrain.llm.llm_client." + WRAPPER_CLASS in names
    assert not [n for n in names for p in PROVIDER_NAMES if n.split(".")[0] == p]
    scan = RUN_APP.read_text(encoding="utf-8").replace(WRAPPER_CLASS, "").lower()
    assert [name for name in PROVIDER_NAMES if name in scan] == []


# ---------------------------------------------------------------- every new file


@pytest.mark.parametrize("path", NEW_FILES, ids=lambda p: p.name)
def test_the_new_files_have_no_forbidden_word(path):
    low = path.read_text(encoding="utf-8").lower()
    assert [word for word in FORBIDDEN_WORDS if word in low] == [], path.name
    if path != RUN_APP:
        assert [name for name in PROVIDER_NAMES if name in low] == [], path.name
    if path == APP:
        assert [word for word in SRC_ONLY_WORDS if word in low] == [], path.name


@pytest.mark.parametrize("path", PYTHON_FILES, ids=lambda p: p.name)
def test_the_new_python_files_never_read_the_real_clock(path):
    text = path.read_text(encoding="utf-8")
    assert find_clock_offenders(text) == [], path.name
    modules = {name.split(".")[0] for name in imported_names(path)}
    assert not modules & BANNED_MODULES, path.name


def test_only_the_page_and_the_local_test_import_streamlit():
    files = sorted((ROOT / "src").rglob("*.py")) + sorted((ROOT / "scripts").glob("*.py"))
    files += sorted((ROOT / "tests").glob("*.py"))
    importers = []
    for path in files:
        if imports_streamlit(imported_names(path)):
            importers.append(path.relative_to(ROOT).as_posix())
    assert importers == ["src/opsbrain/ui/app.py", "tests/test_ui_app_local.py"]
