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
