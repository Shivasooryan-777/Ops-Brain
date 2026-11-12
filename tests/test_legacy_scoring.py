"""Run the pipeline on the real legacy data and check every quality-bar row passes."""

from opsbrain import config
from opsbrain.clean.pipeline import run_legacy_pipeline
from opsbrain.legacy.scoring import render_report, score_legacy


def test_every_quality_bar_row_passes(tmp_path):
    assert (config.ANSWER_KEY_DIR / "key_sellers.csv").is_file(), "answer key is missing"
    db = tmp_path / "silver.duckdb"
    run_legacy_pipeline(config.LEGACY_DIR, db)
    result = score_legacy(db, config.ANSWER_KEY_DIR)
    failed = [(name, evidence) for name, ok, evidence in result["quality_bar"] if not ok]
    assert failed == []
    assert result["b"]["anomalies"] == result["b"]["anomalies_correct"]
    assert "PASS" in render_report(result)
