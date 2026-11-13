"""Saving and loading the models: round trip, model card content, hash, no pickle."""

import json
import re

import numpy as np
import pytest

from opsbrain import config
from opsbrain.model import artifacts, splits, train
from opsbrain.model.settings import FEATURES_BY_CHECKPOINT

MODEL_FILES_SCAN = ["src/opsbrain/model", "scripts"]


@pytest.fixture(scope="module")
def trained():
    assert config.OLIST_FEATURES_DB.is_file(), "features are missing: run scripts/build_features.py"
    assert config.OLIST_SILVER_DB.is_file(), "silver is missing: run scripts/build_olist_silver.py"
    df = splits.load_frame("A")
    return df, train.train_checkpoint(df, "A")


@pytest.fixture
def folder():
    """A scratch folder inside data/tmp. Its files are deleted afterwards."""
    path = config.TMP_DIR / "artifact_test_models"
    path.mkdir(parents=True, exist_ok=True)
    yield path
    for file in path.iterdir():
        file.unlink()
    path.rmdir()


def test_save_then_load_reproduces_identical_predictions(trained, folder):
    df, result = trained
    artifacts.save_artifacts(result, folder)
    loaded = artifacts.load_artifacts("A", folder)
    scored = artifacts.score_dataframe(df, loaded)
    assert np.array_equal(scored["raw_score"].to_numpy(), result.raw_scores)
    # the same again from a second load
    again = artifacts.score_dataframe(df, artifacts.load_artifacts("A", folder))
    assert scored.equals(again)
    # probabilities are consistent with the raw scores and the card's Platt numbers
    z = loaded.card["platt_intercept"] + loaded.card["platt_slope"] * result.raw_scores
    assert np.allclose(scored["p_static"], 1 / (1 + np.exp(-z)))
    assert np.allclose(scored["p_raw"], 1 / (1 + np.exp(-result.raw_scores)))


def test_model_card_has_no_timestamp_and_no_absolute_path(trained, folder):
    _, result = trained
    artifacts.save_artifacts(result, folder)
    text = (folder / "model_card_A.json").read_text(encoding="utf-8")
    card = json.loads(text)
    for key in card:
        assert not re.search(r"time|date|created|stamp|path", key), key
    for forbidden in (str(config.PROJECT_ROOT), "C:\\", "D:\\", "/Users", "\\\\"):
        assert forbidden not in text
    # the only date-like values are the two configured cuts
    dates = re.findall(r"\d{4}-\d{2}-\d{2}", text)
    assert sorted(set(dates)) == sorted({"2017-11-01", "2017-10-01"})
    assert card["model_file"] == "model_A.txt"  # a file name, not a path
    assert card["train_cut"].startswith("2017-11-01") and card["fit_cut"].startswith("2017-10-01")


def test_model_card_content(trained, folder):
    _, result = trained
    card = artifacts.save_artifacts(result, folder)
    assert card["checkpoint"] == "A" and card["n_trees"] == result.best_iteration
    assert card["features"] == FEATURES_BY_CHECKPOINT["A"]
    assert card["category_maps"] == result.category_maps
    assert card["role_counts"] == result.role_counts
    assert card["platt_intercept"] == result.platt.intercept
    assert card["parameters"]["learning_rate"] == 0.03 and card["parameters"]["seed"] == 42


def test_card_hash_matches_the_model_file(trained, folder):
    _, result = trained
    card = artifacts.save_artifacts(result, folder)
    assert card["model_sha256"] == artifacts.sha256_of(folder / "model_A.txt")
    assert re.fullmatch(r"[0-9a-f]{64}", card["model_sha256"])


def test_a_changed_model_file_is_refused(trained, folder):
    _, result = trained
    artifacts.save_artifacts(result, folder)
    with (folder / "model_A.txt").open("a", encoding="utf-8") as f:
        f.write("\n")
    with pytest.raises(ValueError):
        artifacts.load_artifacts("A", folder)


def test_models_are_only_written_to_data_models_or_data_tmp(trained):
    _, result = trained
    with pytest.raises(ValueError):
        artifacts.save_artifacts(result, config.REPORTS_DIR)
    with pytest.raises(ValueError):
        artifacts.check_models_dir(config.PROJECT_ROOT / "data" / "raw")
    assert artifacts.check_models_dir(config.MODELS_DIR) == config.MODELS_DIR.resolve()


def test_real_saved_artifacts_exist_and_their_hashes_match():
    for checkpoint in ("A", "B"):
        loaded = artifacts.load_artifacts(checkpoint)  # raises if the hash differs
        assert loaded.card["checkpoint"] == checkpoint
        assert (config.MODELS_DIR / f"model_{checkpoint}.txt").is_file()


def test_no_pickle_or_joblib_anywhere_in_the_model_code():
    pattern = re.compile(r"(^|\n)\s*(import|from)\s+(pickle|cPickle|joblib|dill|shelve)\b"
                         r"|\b(pickle|joblib)\s*\.\s*(load|loads|dump|dumps)\b")  # fmt: skip
    checked = 0
    for folder in MODEL_FILES_SCAN:
        for path in (config.PROJECT_ROOT / folder).glob("*.py"):
            checked += 1
            assert not pattern.search(path.read_text(encoding="utf-8")), path.name
    assert checked >= 10


def test_models_folder_is_covered_by_gitignore():
    lines = [x.strip() for x in (config.PROJECT_ROOT / ".gitignore").read_text().splitlines()]
    assert "data/" in lines  # covers data/models/ (and data/silver/*.duckdb)
    assert config.MODELS_DIR.relative_to(config.PROJECT_ROOT).parts[0] == "data"
