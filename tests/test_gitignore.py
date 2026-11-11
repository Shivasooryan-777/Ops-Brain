"""The .gitignore must contain every required pattern, one per line."""

from opsbrain import config

REQUIRED = [
    ".venv/", ".env", "data/", "*.duckdb", "*.duckdb.wal", "*.sqlite", "__pycache__/",
    ".pytest_cache/", ".pytest_tmp/", ".ruff_cache/", "CLAUDE.md", "AGENTS.md", "GEMINI.md",
    ".claude/", ".gemini/", ".cursor/", ".cursorrules", ".windsurfrules",
    ".github/copilot-instructions.md", ".aider*", "docs/reference/",
]  # fmt: skip


def _lines():
    text = (config.PROJECT_ROOT / ".gitignore").read_text(encoding="utf-8")
    return [line.strip() for line in text.splitlines()]


def test_required_patterns_present():
    lines = _lines()
    missing = [p for p in REQUIRED if p not in lines]
    assert missing == []


def test_workflows_and_env_example_not_ignored():
    lines = _lines()
    assert ".github/workflows/" not in lines
    assert ".env.example" not in lines
