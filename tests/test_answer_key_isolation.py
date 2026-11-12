"""Only the generator, config and the scoring script may mention the answer key."""

from opsbrain import config

ALLOWED_FILES = {
    "src/opsbrain/config.py",
    "scripts/generate_legacy.py",
    "scripts/score_legacy.py",  # future (Session 1.3)
}
ALLOWED_FOLDERS = ("src/opsbrain/legacy/",)


def test_answer_key_only_mentioned_in_allowed_files():
    offenders = []
    for folder in ("src", "scripts"):
        for path in (config.PROJECT_ROOT / folder).rglob("*.py"):
            rel = path.relative_to(config.PROJECT_ROOT).as_posix()
            text = path.read_text(encoding="utf-8")
            mentions = "answer_key" in text or "ANSWER_KEY" in text
            allowed = rel in ALLOWED_FILES or rel.startswith(ALLOWED_FOLDERS)
            if mentions and not allowed:
                offenders.append(rel)
    assert offenders == []


NEW_OLIST_FILES = [
    "src/opsbrain/clock.py",
    "src/opsbrain/olist/__init__.py",
    "src/opsbrain/olist/tables.py",
    "src/opsbrain/olist/regions.py",
    "src/opsbrain/olist/silver.py",
    "src/opsbrain/olist/contracts.py",
    "src/opsbrain/olist/labels.py",
    "src/opsbrain/olist/summary.py",
    "src/opsbrain/olist/splits.py",
    "scripts/build_olist_silver.py",
    "scripts/report_split_candidates.py",
]


def test_new_olist_modules_never_mention_the_answer_key():
    """The Session 2.1 modules exist, are NOT on the allowed list, and never name the key."""
    for rel in NEW_OLIST_FILES:
        path = config.PROJECT_ROOT / rel
        assert path.is_file(), f"{rel} is missing"
        assert rel not in ALLOWED_FILES and not rel.startswith(ALLOWED_FOLDERS)
        text = path.read_text(encoding="utf-8")
        assert "answer_key" not in text and "ANSWER_KEY" not in text, rel
