"""The final model-level guard: no synthetic (Indian-layer) column is ever a model input.

Real data (these tests FAIL, never skip, if the data is missing).
"""

import json

import lightgbm as lgb
import pytest

from opsbrain import config
from opsbrain.legacy.settings import SYNTHETIC_COLUMNS
from opsbrain.model import splits, train
from opsbrain.model.settings import FEATURES_A, FEATURES_A_V2, FEATURES_B, FEATURES_B_V2
from opsbrain.store.db import get_connection

SYNTHETIC = set(SYNTHETIC_COLUMNS)


def column_names(db, tables_like=None) -> dict:
    """{table: [column names]} of a database, read-only."""
    con = get_connection(db, read_only=True)
    try:
        tables = [
            r[0] for r in con.execute("SELECT table_name FROM information_schema.tables").fetchall()
        ]
        return {
            t: [r[0] for r in con.execute(
                "SELECT column_name FROM information_schema.columns WHERE table_name = ?", [t]
            ).fetchall()]
            for t in tables if tables_like is None or t.startswith(tables_like)
        }  # fmt: skip
    finally:
        con.close()


def test_feature_lists_have_no_synthetic_name():
    for names in (FEATURES_A, FEATURES_B, FEATURES_A_V2, FEATURES_B_V2):
        assert SYNTHETIC.isdisjoint(names)


def test_feature_and_frame_and_prediction_tables_have_no_synthetic_column():
    features = column_names(config.OLIST_FEATURES_DB)
    for table in ("features_A", "features_B", "frame_A", "frame_B"):
        assert table in features and len(features[table]) > 10
        assert SYNTHETIC.isdisjoint(features[table]), table
    predictions = column_names(config.OLIST_PREDICTIONS_DB)
    assert {"pred_A", "pred_B", "pred_A_v2", "pred_B_v2"} <= set(predictions)
    for table, columns in predictions.items():
        assert SYNTHETIC.isdisjoint(columns), table


@pytest.mark.parametrize("variant_suffix", ["", "_v2"])
@pytest.mark.parametrize("checkpoint", ["A", "B"])
def test_model_cards_and_saved_model_files_have_no_synthetic_name(checkpoint, variant_suffix):
    card_path = config.MODELS_DIR / f"model_card_{checkpoint}{variant_suffix}.json"
    card = json.loads(card_path.read_text(encoding="utf-8"))
    assert SYNTHETIC.isdisjoint(card["features"])
    assert SYNTHETIC.isdisjoint(card["category_maps"])
    assert SYNTHETIC.isdisjoint(card.get("dropped_features", []))
    model = lgb.Booster(model_file=str(config.MODELS_DIR / card["model_file"]))
    names = model.feature_name()
    assert names == card["features"]  # the names stored INSIDE the model file
    assert SYNTHETIC.isdisjoint(names)
    text = (config.MODELS_DIR / card["model_file"]).read_text(encoding="utf-8")
    header = next(line for line in text.splitlines() if line.startswith("feature_names="))
    assert SYNTHETIC.isdisjoint(header.split("=", 1)[1].split(" "))


@pytest.mark.parametrize("checkpoint", ["A", "B"])
def test_real_model_matrices_have_no_synthetic_column(checkpoint):
    frame = splits.load_frame(checkpoint)
    assert SYNTHETIC.isdisjoint(frame.columns)  # the frame itself
    for variant in ("v1", "v2"):
        features = train.model_features(checkpoint, variant)
        maps = train.fit_category_maps(frame[frame["role"] == "FIT"], checkpoint, variant)
        matrix = train.build_model_matrix(frame.head(200)[features], checkpoint, maps, variant)
        assert SYNTHETIC.isdisjoint(matrix.columns)


@pytest.mark.parametrize("name", sorted(SYNTHETIC))
def test_negative_control_a_matrix_with_a_synthetic_column_is_rejected(name):
    frame = splits.load_frame("A").head(50)
    features = train.model_features("A", "v2")
    bad = frame[features].assign(**{name: 1})
    maps = train.fit_category_maps(frame, "A", "v2")
    with pytest.raises(ValueError):
        train.build_model_matrix(bad, "A", maps, "v2")
