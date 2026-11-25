"""Tests 27 to 30: source scans, the .env rules, the offline smoke run, the network block.

This file reads ONLY .gitignore and .env.example of the project's settings files (never .env).
Words that other scans look for are built from two pieces here.
"""

import fnmatch
import hashlib
import importlib.util
import re

import pytest
from support_llm import (
    GOOD_ENV,
    SENTINEL_KEY,
    assert_network_blocked,
    block_network,  # noqa: F401
)

from opsbrain import config

ROOT = config.PROJECT_ROOT
SRC_FILES = sorted((ROOT / "src").rglob("*.py"))
SCRIPT_FILES = sorted((ROOT / "scripts").glob("*.py"))
TEST_FILES = sorted((ROOT / "tests").glob("*.py"))
LLM_CLIENT = "src/opsbrain/llm/llm_client.py"
NETWORK_IMPORT = re.compile(
    r"^\s*(?:import|from)\s+(openai|httpx2?|httpcore2?|requests|urllib\.request|socket"
    r"|http\.client|aiohttp)\b", re.MULTILINE)  # fmt: skip
DOTENV_CALL = "load_" + "dotenv"
KEY_SHAPES = [
    re.compile("AI" + r"za[0-9A-Za-z_\-]{20,}"),
    re.compile("s" + r"k-[0-9A-Za-z_\-]{20,}"),
]
NEW_MODULES = [ROOT / "src" / "opsbrain" / "agent" / name for name in
               ("llm_types.py", "schema_tools.py", "fake_llm.py", "prompts.py", "output_checks.py",
                "assistant.py")] + [ROOT / LLM_CLIENT, ROOT / "scripts" / "smoke_test_llm.py"]  # fmt: skip
FORBIDDEN_TOKENS = ["datetime.now", "date.today", "time.time", "time.sle" + "ep", "utcnow",
                    "perf_" + "counter", "CURRENT_TIMESTAMP", "CURRENT_DATE", "CURRENT_TIME",
                    "pick" + "le", "job" + "lib", "uu" + "id", "ran" + "dom"]  # fmt: skip
BARE_NOW_CALL = re.compile(r"(?<![.\w])now\s*\(\s*\)")


def rel(path) -> str:
    return path.relative_to(ROOT).as_posix()


def load_smoke_script():
    path = ROOT / "scripts" / "smoke_test_llm.py"
    spec = importlib.util.spec_from_file_location("smoke_test_llm", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_network_is_blocked_here():
    assert_network_blocked()


# 27
def test_only_the_model_wrapper_imports_a_network_library():
    importers = {}
    for path in SRC_FILES + SCRIPT_FILES:
        found = set(NETWORK_IMPORT.findall(path.read_text(encoding="utf-8")))
        if found:
            importers[rel(path)] = found
    assert importers == {LLM_CLIENT: {"openai"}}
    assert all("urllib.request" not in p.read_text(encoding="utf-8") for p in SRC_FILES)


def test_negative_control_the_import_scan_sees_planted_imports():
    planted = "import requests\nfrom httpx2 import Client\nimport urllib.request\nimport socket\n"
    assert set(NETWORK_IMPORT.findall(planted)) == {"requests", "httpx2", "urllib.request",
                                                     "socket"}  # fmt: skip


def test_dotenv_is_called_only_by_the_smoke_script():
    users = [rel(p) for p in SRC_FILES + SCRIPT_FILES + TEST_FILES
             if DOTENV_CALL in p.read_text(encoding="utf-8")]  # fmt: skip
    assert users == ["scripts/smoke_test_llm.py"]


def test_nothing_in_src_reads_the_process_environment():
    for path in SRC_FILES:
        text = path.read_text(encoding="utf-8")
        assert "os.environ" not in text and "getenv" not in text, rel(path)


# The ONE known fake value: the 3.1 redaction test (tests/test_audit_log.py, not edited) names it.
KNOWN_FAKE = "s" + "k-THIS-IS-A-FAKE-SECRET-12345"


def test_no_file_contains_a_string_shaped_like_a_real_key():
    files = SRC_FILES + SCRIPT_FILES + TEST_FILES + sorted((ROOT / "docs").rglob("*.md"))
    files += [ROOT / ".env.example", ROOT / "requirements.txt"]
    offenders = []
    for path in files:
        text = path.read_text(encoding="utf-8")
        found = [m.group(0) for shape in KEY_SHAPES for m in shape.finditer(text)]
        if [value for value in found if value != KNOWN_FAKE]:
            offenders.append(rel(path))
    assert offenders == []
    assert KEY_SHAPES[0].search("AI" + "za" + "Q" * 30) and KEY_SHAPES[1].search(SENTINEL_KEY)


def gitignore_patterns():
    lines = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    return [line.strip() for line in lines if line.strip() and not line.startswith("#")]


def test_env_is_ignored_and_env_example_is_not():
    patterns = gitignore_patterns()
    assert ".env" in patterns
    assert not [p for p in patterns if fnmatch.fnmatch(".env.example", p)]


def test_env_example_holds_names_only():
    text = (ROOT / ".env.example").read_text(encoding="utf-8")
    settings = dict(line.split("=", 1) for line in text.splitlines()
                    if line and not line.startswith("#"))  # fmt: skip
    assert settings == {"LLM_API_KEY": "", "LLM_BASE_URL": GOOD_ENV["LLM_BASE_URL"],
                        "LLM_MODEL": GOOD_ENV["LLM_MODEL"]}  # fmt: skip
    comments = [line for line in text.splitlines() if line.startswith("#")]
    assert any(".env" in c and "Notepad" in c for c in comments)


# 28
@pytest.mark.parametrize("path", NEW_MODULES, ids=lambda p: p.name)
def test_new_modules_have_no_clock_random_or_pickle_tokens(path):
    text = path.read_text(encoding="utf-8")
    assert [t for t in FORBIDDEN_TOKENS if t.lower() in text.lower()] == []
    assert BARE_NOW_CALL.search(text) is None


def test_negative_control_the_token_scan_sees_planted_text():
    planted = "x = now()\nimport " + "ran" + "dom\n"
    assert BARE_NOW_CALL.search(planted) and [t for t in FORBIDDEN_TOKENS if t in planted]


# 29
@pytest.mark.slow
def test_the_offline_smoke_run_works_end_to_end(tmp_path, capsys):
    smoke = load_smoke_script()
    db = tmp_path / "offline.sqlite"
    assert smoke.main(["--offline", "--db", str(db)], env=dict(GOOD_ENV)) == 0
    out = capsys.readouterr().out
    assert SENTINEL_KEY not in out
    for question in smoke.DEFAULT_QUESTIONS:
        assert f"=== Q: {question}" in out
    assert out.count("--- status: ok |") == len(smoke.DEFAULT_QUESTIONS)
    assert "verify_chain: ok = True" in out
    before = hashlib.sha256(db.read_bytes()).hexdigest()
    assert smoke.main(["--offline", "--db", str(db)]) == 1  # an existing file is never reused
    assert "already exists" in capsys.readouterr().out
    assert hashlib.sha256(db.read_bytes()).hexdigest() == before


@pytest.mark.parametrize("env", [{}, {"LLM_BASE_URL": GOOD_ENV["LLM_BASE_URL"]},
                                 dict(GOOD_ENV, LLM_BASE_URL="http://api.groq.com/v1")],
                         ids=["empty", "no_key", "bad_url"])  # fmt: skip
def test_real_mode_refuses_to_start_without_good_settings(monkeypatch, capsys, env):
    smoke = load_smoke_script()

    def never(*args, **kwargs):
        raise AssertionError("the .env file must not be read in this test")

    monkeypatch.setattr(smoke, "load_env_file", never)
    assert smoke.main([], env=env) == 2
    out = capsys.readouterr().out
    assert "Cannot start" in out and "LLM_" in out and SENTINEL_KEY not in out
    assert "Traceback" not in out
