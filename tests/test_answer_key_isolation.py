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


NEW_FEATURE_FILES = [
    "src/opsbrain/ontology/__init__.py",
    "src/opsbrain/ontology/objects.py",
    "src/opsbrain/ontology/stages.py",
    "src/opsbrain/ontology/links.py",
    "src/opsbrain/ontology/actions.py",
    "src/opsbrain/model/__init__.py",
    "src/opsbrain/model/settings.py",
    "src/opsbrain/model/features.py",
    "src/opsbrain/model/frames.py",
    "src/opsbrain/model/metrics.py",
    "src/opsbrain/model/baseline.py",
    "src/opsbrain/model/summary.py",
    "scripts/build_features.py",
    "scripts/run_baseline.py",
    "scripts/fingerprint_features.py",
    # Session 2.3
    "src/opsbrain/model/splits.py",
    "src/opsbrain/model/signal.py",
    "src/opsbrain/model/train.py",
    "src/opsbrain/model/calibrate.py",
    "src/opsbrain/model/evaluate.py",
    "src/opsbrain/model/artifacts.py",
    "src/opsbrain/model/predictions.py",
    "src/opsbrain/model/report.py",
    "scripts/run_signal_diagnostics.py",
    "scripts/train_models.py",
    # Session 2.3b
    "src/opsbrain/model/recal_intercept.py",
    "src/opsbrain/model/recal_diagnostics.py",
    "src/opsbrain/model/adoption.py",
    "src/opsbrain/model/evaluate_v2.py",
    "src/opsbrain/model/report_v2.py",
    "scripts/train_models_v2.py",
    "scripts/fingerprint_model_outputs.py",
    # Session 2.4
    "src/opsbrain/model/costs.py",
    "src/opsbrain/model/policies.py",
    "src/opsbrain/model/ops_data.py",
    "src/opsbrain/model/ops_eval.py",
    "src/opsbrain/model/fairness.py",
    "src/opsbrain/model/stress.py",
    "src/opsbrain/model/serving.py",
    "src/opsbrain/model/report_ops.py",
    "scripts/run_ops_report.py",
    "scripts/explain_order.py",
    "scripts/benchmark_one_order.py",
]


def test_session_2_2_modules_never_mention_the_answer_key():
    """The Session 2.2 modules exist, are NOT on the allowed list, and never name the key."""
    for rel in NEW_FEATURE_FILES:
        path = config.PROJECT_ROOT / rel
        assert path.is_file(), f"{rel} is missing"
        assert rel not in ALLOWED_FILES and not rel.startswith(ALLOWED_FOLDERS)
        text = path.read_text(encoding="utf-8")
        assert "answer_key" not in text and "ANSWER_KEY" not in text, rel


def test_session_2_2_modules_never_touch_raw_or_legacy_data():
    """The new modules read only silver and features: no raw, legacy or bronze folder."""
    for rel in NEW_FEATURE_FILES:
        text = (config.PROJECT_ROOT / rel).read_text(encoding="utf-8")
        for name in ("RAW_DIR", "LEGACY_DIR", "BRONZE_DB", "BRONZE_DIR", "data/raw", "data/legacy"):
            assert name not in text, (rel, name)
