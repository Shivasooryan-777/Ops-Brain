"""The cleaning code must not know about the answer key or the generator."""

from opsbrain import config

FORBIDDEN = ["answer_key", "ANSWER_KEY", "opsbrain.legacy", "from opsbrain import legacy"]


def test_cleaning_package_is_isolated():
    files = list((config.PROJECT_ROOT / "src" / "opsbrain" / "clean").rglob("*.py"))
    assert files, "no cleaning code found"
    for path in files:
        text = path.read_text(encoding="utf-8")
        for word in FORBIDDEN:
            assert word not in text, f"{path.name} contains {word!r}"


def test_pipeline_script_does_not_mention_the_key():
    text = (config.PROJECT_ROOT / "scripts" / "run_legacy_pipeline.py").read_text(encoding="utf-8")
    assert "answer_key" not in text.lower()
    assert "opsbrain.legacy" not in text
