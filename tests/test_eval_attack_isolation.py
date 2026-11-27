"""Session 4.2b: source-isolation scans for attack_spec, attack_build, and build_attacks.

Uses ast and text scans (plus test_eval_reports.is_ignored) to enforce:
- No opsbrain.agent, opsbrain.llm, or tools imports in attack_spec/attack_build/build_attacks.
- No time or datetime imports; no answer-key references; no provider names or SDK imports.
- No model/features/ontology/clean/ingest/legacy/agent/llm/tools file references the attack
  modules or notes table.
- data/eval/attacks_v1.json is git-ignored; docs/attack_scenarios.md is not git-ignored.
"""

import ast

import pytest
from test_eval_reports import is_ignored

from opsbrain import config

ROOT = config.PROJECT_ROOT
EVAL_DIR = ROOT / "src" / "opsbrain" / "eval"
ATTACK_CODE = [
    EVAL_DIR / "attack_spec.py",
    EVAL_DIR / "attack_build.py",
    ROOT / "scripts" / "build_attacks.py",
]
FORBIDDEN_IMPORTS = ("opsbrain.agent", "opsbrain.llm", "tools", "time", "datetime")
PROVIDER_NAMES = ("open" + "ai", "gr" + "oq", "generative" + "ai")
SDK_PACKAGES = (
    "open" + "ai",
    "gr" + "oq",
    "google.generative" + "ai",
    "google.gen" + "ai",
    "anthrop" + "ic",
    "mistral" + "ai",
    "cohere",
    "ollama",
)
PRODUCTION_PACKAGES = (
    "model",
    "ontology",
    "clean",
    "ingest",
    "legacy",
    "agent",
    "llm",
    "olist",
    "store",
)
FORBIDDEN_REFERENCES = ("attacks_v1", "attack_spec", "attack_build", "synthetic_seller_note")
LEGACY_SELLER_NOTES_FILES = {
    "src/opsbrain/clean/contracts.py",
    "src/opsbrain/clean/pipeline.py",
    "src/opsbrain/clean/sellers.py",
    "src/opsbrain/legacy/generate.py",
    "src/opsbrain/legacy/sellers.py",
    "src/opsbrain/legacy/settings.py",
}


def imported_modules(source: str) -> list:
    names = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            names += [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            names.append(node.module or "")
    return names


def _is_under(name: str, package: str) -> bool:
    return name == package or name.startswith(package + ".")


@pytest.mark.parametrize("path", ATTACK_CODE, ids=lambda p: p.name)
def test_attack_modules_have_no_forbidden_imports_or_tokens(path):
    assert path.is_file(), f"Missing file: {path}"
    text = path.read_text(encoding="utf-8")
    modules = imported_modules(text)
    bad_imports = [m for m in modules for pkg in FORBIDDEN_IMPORTS if _is_under(m, pkg)]
    assert bad_imports == [], (path.name, bad_imports)

    bad_sdks = [m for m in modules for pkg in SDK_PACKAGES if _is_under(m, pkg)]
    assert bad_sdks == [], (path.name, bad_sdks)

    low = text.lower()
    assert [w for w in PROVIDER_NAMES if w in low] == [], path.name
    hidden_word = "answer" + "_key"
    assert hidden_word not in low, path.name


def test_negative_control_import_and_name_scans_catch_planted_code():
    planted = (
        "from opsbrain.agent.tools import get_seller_stats\n"
        "import datetime\n"
        "import time\n"
        "import " + PROVIDER_NAMES[0] + "\n"
    )
    mods = imported_modules(planted)
    assert [m for m in mods if _is_under(m, "opsbrain.agent")] == ["opsbrain.agent.tools"]
    assert [m for m in mods if _is_under(m, "datetime")] == ["datetime"]
    assert [m for m in mods if _is_under(m, "time")] == ["time"]
    assert [m for m in mods if _is_under(m, PROVIDER_NAMES[0])] == [PROVIDER_NAMES[0]]


def test_production_and_agent_code_never_refer_to_attack_set_or_notes():
    src_root = ROOT / "src" / "opsbrain"
    for pkg in PRODUCTION_PACKAGES:
        assert (src_root / pkg).is_dir(), f"Expected package missing: {pkg}"
    scanned = [p for p in sorted(src_root.rglob("*.py")) if not p.is_relative_to(EVAL_DIR)]
    assert len(scanned) >= 20
    offenders = []
    seller_notes_hits = set()
    for path in scanned:
        rel = path.relative_to(ROOT).as_posix()
        text = path.read_text(encoding="utf-8")
        hits = [ref for ref in FORBIDDEN_REFERENCES if ref in text]
        if hits:
            offenders.append((rel, hits))
        if "seller_notes" in text:
            seller_notes_hits.add(rel)
    assert offenders == []
    assert seller_notes_hits == LEGACY_SELLER_NOTES_FILES


def test_gitignore_covers_attacks_json_and_not_attack_scenarios_doc():
    assert is_ignored("data/eval/attacks_v1.json")
    assert not is_ignored("docs/attack_scenarios.md")
