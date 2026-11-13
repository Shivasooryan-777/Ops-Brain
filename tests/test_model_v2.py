"""Variant v2 (no network features): feature lists, matrix, determinism, no peeking, artifacts."""

import json
import re

import numpy as np
import pandas as pd
import pytest
from test_model_matrix import tiny_frame

from opsbrain import config
from opsbrain.legacy.settings import SYNTHETIC_COLUMNS
from opsbrain.model import artifacts, splits, train
from opsbrain.model.settings import (
    DROPPED_IN_V2,
    FEATURES_A,
    FEATURES_A_V2,
    FEATURES_B,
    FEATURES_B_V2,
    model_features,
)

DROPPED = ("network_recent_n_30d", "network_recent_late_rate_30d")
SCRAMBLE_SEED = 20261113


# ---------------------------------------------------------------- feature lists and matrix


def test_v2_lists_are_the_v1_lists_minus_exactly_the_two_dropped_names_in_the_same_order():
    assert DROPPED_IN_V2 == DROPPED
    assert FEATURES_A_V2 == [f for f in FEATURES_A if f not in DROPPED]
    assert FEATURES_B_V2 == [f for f in FEATURES_B if f not in DROPPED]
    assert len(FEATURES_A) - len(FEATURES_A_V2) == 2
    assert len(FEATURES_B) - len(FEATURES_B_V2) == 2
    for name in DROPPED:  # the v1 lists are unchanged
        assert name in FEATURES_A and name in FEATURES_B
        assert name not in FEATURES_A_V2 and name not in FEATURES_B_V2
    assert model_features("A", "v1") == FEATURES_A and model_features("B", "v2") == FEATURES_B_V2
    with pytest.raises(ValueError):
        model_features("A", "v3")


@pytest.mark.parametrize("checkpoint", ["A", "B"])
def test_v2_matrix_has_no_network_column_and_follows_the_v2_list(checkpoint):
    full = tiny_frame(checkpoint)
    v2_frame = full.drop(columns=list(DROPPED))
    maps = train.fit_category_maps(v2_frame, checkpoint, "v2")
    matrix = train.build_model_matrix(v2_frame, checkpoint, maps, "v2")
    assert list(matrix.columns) == model_features(checkpoint, "v2")
    assert not set(DROPPED) & set(matrix.columns)


@pytest.mark.parametrize("name", DROPPED)
def test_v2_matrix_rejects_a_column_outside_the_variant_list(name):
    frame = tiny_frame("A")  # still holds both network columns
    maps = train.fit_category_maps(frame, "A", "v2")
    with pytest.raises(ValueError):
        train.build_model_matrix(frame, "A", maps, "v2")
    v2_frame = frame.drop(columns=list(DROPPED))
    v2_frame[name] = 1.0
    with pytest.raises(ValueError):
        train.build_model_matrix(v2_frame, "A", maps, "v2")


def test_v1_matrix_still_needs_the_network_columns():
    frame = tiny_frame("A").drop(columns=list(DROPPED))
    with pytest.raises(ValueError):
        train.build_model_matrix(frame, "A", {}, "v1")


@pytest.mark.parametrize("extra", ["order_id", "is_late", "order_status", *SYNTHETIC_COLUMNS])
def test_v2_matrix_rejects_meta_label_status_and_synthetic_columns(extra):
    frame = tiny_frame("B").drop(columns=list(DROPPED))
    maps = train.fit_category_maps(frame, "B", "v2")
    frame[extra] = 1
    with pytest.raises(ValueError):
        train.build_model_matrix(frame, "B", maps, "v2")


@pytest.mark.parametrize("checkpoint", ["A", "B"])
def test_no_synthetic_column_or_forbidden_text_in_the_v2_inputs(checkpoint):
    names = model_features(checkpoint, "v2")
    assert not set(names) & set(SYNTHETIC_COLUMNS)
    for name in names:
        for text in train.FORBIDDEN_INPUT_TEXTS:
            assert text not in name, (name, text)
    train.check_input_columns(names, checkpoint, "v2")  # accepts exactly the v2 list


# ---------------------------------------------------------------- real data


@pytest.fixture(scope="module")
def frames():
    assert config.OLIST_FEATURES_DB.is_file(), "features are missing: run scripts/build_features.py"
    assert config.OLIST_SILVER_DB.is_file(), "silver is missing: run scripts/build_olist_silver.py"
    return {c: splits.load_frame(c) for c in ("A", "B")}


def scramble(df):
    """A copy with the labels of every TEST and NEITHER row randomly flipped (fixed seed)."""
    out = df.copy()
    outside = df["role"].isin(["TEST", "NEITHER"]).to_numpy()
    flip = np.random.default_rng(SCRAMBLE_SEED).random(len(df)) < 0.5
    change = outside & flip
    out.loc[change, "is_late"] = 1 - out.loc[change, "is_late"]
    assert change.sum() > 1000
    return out


@pytest.fixture(scope="module")
def trained(frames):
    out = {}
    for cp in ("A", "B"):
        out[cp] = {
            "orig": train.train_checkpoint(frames[cp], cp, "v2"),
            "scrambled": train.train_checkpoint(scramble(frames[cp]), cp, "v2"),
        }
    out["A"]["again"] = train.train_checkpoint(frames["A"], "A", "v2")
    return out


def model_text(result):
    return result.booster.model_to_string(num_iteration=result.best_iteration)


def test_v2_training_is_deterministic(trained):
    first, second = trained["A"]["orig"], trained["A"]["again"]
    assert model_text(first) == model_text(second)
    assert first.best_iteration == second.best_iteration and first.platt == second.platt
    assert np.array_equal(first.raw_scores, second.raw_scores)


@pytest.mark.parametrize("checkpoint", ["A", "B"])
def test_v2_scrambled_test_and_neither_labels_change_nothing(trained, frames, checkpoint):
    orig, scrambled = trained[checkpoint]["orig"], trained[checkpoint]["scrambled"]
    assert orig.variant == "v2"
    assert model_text(orig) == model_text(scrambled)
    assert orig.best_iteration == scrambled.best_iteration
    assert orig.platt == scrambled.platt
    keep = frames[checkpoint]["role"].isin(["FIT", "VALID"]).to_numpy()
    assert np.array_equal(orig.raw_scores[keep], scrambled.raw_scores[keep])


def test_v2_model_really_has_no_network_features(trained):
    names = trained["A"]["orig"].booster.feature_name()
    assert names == FEATURES_A_V2
    assert not set(DROPPED) & set(names)


# ---------------------------------------------------------------- artifacts


@pytest.fixture
def folder():
    """A scratch folder in data/tmp. Its files are deleted one by one (no recursive delete)."""
    path = config.TMP_DIR / "v2_test_models"
    path.mkdir(parents=True, exist_ok=True)
    yield path
    for file in path.iterdir():
        file.unlink()
    path.rmdir()


def test_v1_model_files_still_match_the_hashes_in_the_v1_cards():
    for checkpoint in ("A", "B"):
        card_path = config.MODELS_DIR / f"model_card_{checkpoint}.json"
        card = json.loads(card_path.read_text(encoding="utf-8"))
        model_path = config.MODELS_DIR / card["model_file"]
        assert artifacts.sha256_of(model_path) == card["model_sha256"]
        assert card["model_file"] == f"model_{checkpoint}.txt"
        assert "variant" not in card  # the v1 card format did not change


def test_the_shared_code_path_still_reproduces_the_v1_files_byte_for_byte(frames, folder):
    """v1 behaviour is unchanged: retraining v1 with the new code gives identical files."""
    result = train.train_checkpoint(frames["A"], "A")  # default variant = v1
    artifacts.save_artifacts(result, folder)
    for name in ("model_A.txt", "model_card_A.json"):
        assert (folder / name).read_bytes() == (config.MODELS_DIR / name).read_bytes()


def test_v2_cards_have_no_timestamp_no_absolute_path_and_a_matching_hash(trained, folder):
    for checkpoint in ("A", "B"):
        card = artifacts.save_artifacts(trained[checkpoint]["orig"], folder)
        text = (folder / f"model_card_{checkpoint}_v2.json").read_text(encoding="utf-8")
        for key in card:
            assert not re.search(r"time|date|created|stamp|path", key), key
        for forbidden in (str(config.PROJECT_ROOT), "C:\\", "D:\\", "/Users", "\\\\"):
            assert forbidden not in text
        assert sorted(set(re.findall(r"\d{4}-\d{2}-\d{2}", text))) == ["2017-10-01", "2017-11-01"]
        assert card["variant"] == "v2_no_network_features"
        assert card["dropped_features"] == list(DROPPED)
        assert "post-hoc" in card["note"].lower()
        assert card["model_file"] == f"model_{checkpoint}_v2.txt"
        assert card["model_sha256"] == artifacts.sha256_of(folder / card["model_file"])
        assert card["features"] == model_features(checkpoint, "v2")


def test_v2_save_then_load_gives_identical_predictions(trained, frames, folder):
    result = trained["A"]["orig"]
    artifacts.save_artifacts(result, folder)
    loaded = artifacts.load_artifacts("A", folder, variant="v2")
    scored = artifacts.score_dataframe(frames["A"], loaded)
    assert np.array_equal(scored["raw_score"].to_numpy(), result.raw_scores)
    z = loaded.card["platt_intercept"] + loaded.card["platt_slope"] * result.raw_scores
    assert np.allclose(scored["p_static"], 1 / (1 + np.exp(-z)))


def test_the_real_v2_files_exist_load_and_do_not_touch_the_v1_names():
    for checkpoint in ("A", "B"):
        loaded = artifacts.load_artifacts(checkpoint, variant="v2")  # raises if the hash differs
        assert loaded.card["variant"] == "v2_no_network_features"
        assert (config.MODELS_DIR / f"model_{checkpoint}_v2.txt").is_file()
        assert (config.MODELS_DIR / f"model_card_{checkpoint}_v2.json").is_file()
        assert artifacts.load_artifacts(checkpoint).card["model_file"] == f"model_{checkpoint}.txt"


def test_v2_prediction_tables_exist_with_the_extra_columns_and_v1_tables_are_untouched():
    con = None
    from opsbrain.store.db import get_connection

    con = get_connection(config.OLIST_PREDICTIONS_DB, read_only=True)
    try:
        for checkpoint in ("A", "B"):
            v2 = con.execute(f"SELECT * FROM pred_{checkpoint}_v2").df()
            v1 = con.execute(f"SELECT * FROM pred_{checkpoint}").df()
            assert len(v2) == len(v1) and set(v2["order_id"]) == set(v1["order_id"])
            assert list(v2.columns) == list(v1.columns) + ["p_rolling_r2", "rolling_r2_fallback"]
            assert list(v1.columns) == artifacts_pred_columns()
            defined = v2[v2["p_rolling_r2"].notna()]
            assert set(defined["role"]) == {"TEST"}
            assert defined["rolling_r2_fallback"].notna().all()
            assert v2.loc[v2["p_rolling_r2"].isna(), "rolling_r2_fallback"].isna().all()
            assert isinstance(v1, pd.DataFrame)
    finally:
        con.close()


def artifacts_pred_columns():
    from opsbrain.model.predictions import PRED_COLUMNS

    return PRED_COLUMNS


def test_no_pickle_or_joblib_in_the_v2_code():
    pattern = re.compile(
        r"(^|\n)\s*(import|from)\s+(pickle|cPickle|joblib|dill|shelve)\b"
        r"|\b(pickle|joblib)\s*\.\s*(load|loads|dump|dumps)\b"
    )
    new_files = [
        "src/opsbrain/model/recal_intercept.py",
        "src/opsbrain/model/recal_diagnostics.py",
        "src/opsbrain/model/adoption.py",
        "src/opsbrain/model/evaluate_v2.py",
        "src/opsbrain/model/report_v2.py",
        "scripts/train_models_v2.py",
        "scripts/fingerprint_model_outputs.py",
    ]
    for rel in new_files:
        path = config.PROJECT_ROOT / rel
        assert path.is_file(), rel
        assert not pattern.search(path.read_text(encoding="utf-8")), rel
