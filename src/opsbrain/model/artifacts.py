"""Save and load the models. Plain text and JSON only: NEVER pickle or joblib.

- model_<A|B>.txt        LightGBM text format (the library's save_model)
- model_card_<A|B>.json  checkpoint, feature list, category maps, parameters, number of trees,
                         role counts, Platt intercept and slope, TRAIN_CUT, FIT_CUT, and the
                         SHA-256 of the model text file. No real timestamps, no paths.
"""

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

import lightgbm as lgb
import numpy as np
import pandas as pd

from opsbrain import config
from opsbrain.model.calibrate import Platt, apply_platt, sigmoid
from opsbrain.model.settings import (
    EARLY_STOPPING_ROUNDS,
    FEATURES_BY_CHECKPOINT,
    LGBM_PARAMS,
    MAX_TREES,
)
from opsbrain.model.train import TrainResult, build_model_matrix


def check_models_dir(directory) -> Path:
    """Allow only data/models (the real place) or data/tmp (scratch), both inside the project."""
    path = Path(directory).resolve()
    for allowed in (config.MODELS_DIR.resolve(), config.TMP_DIR.resolve()):
        if path == allowed or allowed in path.parents:
            return path
    raise ValueError(f"Refusing to write models to {path}: use data/models or data/tmp.")


def sha256_of(path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def model_file_name(checkpoint: str) -> str:
    return f"model_{checkpoint}.txt"


def card_file_name(checkpoint: str) -> str:
    return f"model_card_{checkpoint}.json"


def build_card(result: TrainResult, model_sha256: str) -> dict:
    """The model card as a plain dict (JSON-ready)."""
    return {
        "checkpoint": result.checkpoint,
        "features": FEATURES_BY_CHECKPOINT[result.checkpoint],
        "category_maps": result.category_maps,
        "parameters": {
            **LGBM_PARAMS,
            "max_trees": MAX_TREES,
            "early_stopping_rounds": EARLY_STOPPING_ROUNDS,
        },
        "n_trees": result.best_iteration,
        "role_counts": result.role_counts,
        "platt_intercept": result.platt.intercept,
        "platt_slope": result.platt.slope,
        "train_cut": config.TRAIN_CUT.strftime("%Y-%m-%d %H:%M:%S"),
        "fit_cut": config.FIT_CUT.strftime("%Y-%m-%d %H:%M:%S"),
        "model_file": model_file_name(result.checkpoint),
        "model_sha256": model_sha256,
    }


def save_artifacts(result: TrainResult, directory=None) -> dict:
    """Write the model text file and the model card. Returns the card."""
    folder = check_models_dir(directory or config.MODELS_DIR)
    folder.mkdir(parents=True, exist_ok=True)
    model_path = folder / model_file_name(result.checkpoint)
    result.booster.save_model(str(model_path), num_iteration=result.best_iteration)
    card = build_card(result, sha256_of(model_path))
    text = json.dumps(card, indent=2, sort_keys=True)
    (folder / card_file_name(result.checkpoint)).write_text(text + "\n", encoding="utf-8")
    return card


@dataclass
class Artifacts:
    checkpoint: str
    booster: lgb.Booster
    card: dict

    @property
    def platt(self) -> Platt:
        return Platt(self.card["platt_intercept"], self.card["platt_slope"])


def load_artifacts(checkpoint: str, directory=None) -> Artifacts:
    """Load the model and card. Refuses a model file whose SHA-256 differs from the card."""
    folder = check_models_dir(directory or config.MODELS_DIR)
    card = json.loads((folder / card_file_name(checkpoint)).read_text(encoding="utf-8"))
    model_path = folder / card["model_file"]
    if sha256_of(model_path) != card["model_sha256"]:
        raise ValueError(f"{model_path.name} does not match the SHA-256 in its model card")
    booster = lgb.Booster(model_file=str(model_path))
    return Artifacts(checkpoint, booster, card)


def score_dataframe(frame_df: pd.DataFrame, artifacts: Artifacts) -> pd.DataFrame:
    """Raw log-odds, raw probability and static-calibrated probability for a frame.

    `frame_df` may hold more columns than the features; only the feature columns are used.
    """
    features = artifacts.card["features"]
    matrix = build_model_matrix(frame_df[features], artifacts.checkpoint,
                                artifacts.card["category_maps"])  # fmt: skip
    raw = np.asarray(artifacts.booster.predict(matrix, raw_score=True))
    return pd.DataFrame(
        {
            "raw_score": raw,
            "p_raw": sigmoid(raw),
            "p_static": apply_platt(raw, artifacts.platt),
        },
        index=frame_df.index,
    )
