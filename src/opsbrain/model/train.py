"""LightGBM training for one checkpoint (CPU only, deterministic, ONE fixed parameter set).

The model is fit on FIT rows only. The VALID rows are used for early stopping (the number of
trees) and, afterwards, for the static Platt calibrator. TEST and NEITHER rows are never used for
any fitting or any choice here.
"""

from dataclasses import dataclass

import lightgbm as lgb
import numpy as np
import pandas as pd

from opsbrain.legacy.settings import SYNTHETIC_COLUMNS
from opsbrain.model.calibrate import Platt, fit_platt
from opsbrain.model.settings import (
    BOOLEAN_FEATURES,
    CATEGORICAL_FEATURES,
    EARLY_STOPPING_ROUNDS,
    LGBM_PARAMS,
    MAX_TREES,
    model_features,
)
from opsbrain.model.splits import role_counts

# Texts that may never appear in a model input column name.
FORBIDDEN_INPUT_TEXTS = ["status", "is_late", "days_late", "review", "delivered", "label"]


# ---------------------------------------------------------------- the model matrix


def categorical_features_of(checkpoint: str, variant: str = "v1") -> list:
    return [f for f in model_features(checkpoint, variant) if f in CATEGORICAL_FEATURES]


def fit_category_maps(fit_df: pd.DataFrame, checkpoint: str, variant: str = "v1") -> dict:
    """For every categorical feature: the sorted list of categories seen in the FIT rows ONLY."""
    maps = {}
    for feature in categorical_features_of(checkpoint, variant):
        values = fit_df[feature].dropna().astype(str).unique().tolist()
        maps[feature] = sorted(values)
    return maps


def check_input_columns(columns, checkpoint: str, variant: str = "v1") -> None:
    """Raise unless the columns are exactly the feature list of the checkpoint and variant."""
    features = model_features(checkpoint, variant)
    extra = [c for c in columns if c not in features]
    if extra:
        raise ValueError(f"Columns that are not model features: {extra}")
    missing = [f for f in features if f not in list(columns)]
    if missing:
        raise ValueError(f"Missing feature columns: {missing}")
    bad = [f for f in features if f in SYNTHETIC_COLUMNS]
    bad += [f for f in features if any(t in f for t in FORBIDDEN_INPUT_TEXTS)]
    if bad:
        raise ValueError(f"Forbidden feature names: {bad}")


def build_model_matrix(
    frame_df: pd.DataFrame, checkpoint: str, category_maps: dict, variant: str = "v1"
) -> pd.DataFrame:
    """The model input matrix: exactly the feature list of the checkpoint and variant, in order.

    `frame_df` must hold ONLY feature columns (anything else raises). Text features become pandas
    categoricals with the FIT category list (unseen values become missing); booleans become 0/1;
    NULL stays NULL (NaN). Nothing is imputed.
    """
    check_input_columns(list(frame_df.columns), checkpoint, variant)
    matrix = {}
    for feature in model_features(checkpoint, variant):
        column = frame_df[feature]
        if feature in CATEGORICAL_FEATURES:
            as_text = column.where(column.isna(), column.astype(str))
            matrix[feature] = pd.Categorical(as_text, categories=category_maps[feature])
        elif feature in BOOLEAN_FEATURES:
            matrix[feature] = column.map({True: 1.0, False: 0.0}).astype(float)
        else:
            matrix[feature] = pd.to_numeric(column, errors="coerce").astype(float)
    return pd.DataFrame(matrix, index=frame_df.index)


# ---------------------------------------------------------------- training


@dataclass
class TrainResult:
    checkpoint: str
    booster: lgb.Booster
    best_iteration: int
    category_maps: dict
    platt: Platt
    raw_scores: np.ndarray  # raw log-odds for EVERY row of the frame (same order as the input)
    role_counts: dict
    variant: str = "v1"


def train_checkpoint(df: pd.DataFrame, checkpoint: str, variant: str = "v1") -> TrainResult:
    """Train one model from a frame with roles. Uses only FIT (fit) and VALID (stop, calibrate)."""
    features = model_features(checkpoint, variant)
    fit = df[df["role"] == "FIT"]
    valid = df[df["role"] == "VALID"]
    maps = fit_category_maps(fit, checkpoint, variant)
    x_fit = build_model_matrix(fit[features], checkpoint, maps, variant)
    x_valid = build_model_matrix(valid[features], checkpoint, maps, variant)
    train_set = lgb.Dataset(x_fit, label=fit["is_late"].to_numpy())
    valid_set = lgb.Dataset(x_valid, label=valid["is_late"].to_numpy(), reference=train_set)
    booster = lgb.train(
        dict(LGBM_PARAMS),
        train_set,
        num_boost_round=MAX_TREES,
        valid_sets=[valid_set],
        valid_names=["valid"],
        callbacks=[lgb.early_stopping(EARLY_STOPPING_ROUNDS, verbose=False)],
    )
    best = int(booster.best_iteration or booster.current_iteration())
    x_all = build_model_matrix(df[features], checkpoint, maps, variant)
    raw = booster.predict(x_all, raw_score=True, num_iteration=best)
    valid_raw = raw[(df["role"] == "VALID").to_numpy()]
    platt = fit_platt(valid_raw, valid["is_late"].to_numpy())
    return TrainResult(
        checkpoint, booster, best, maps, platt, np.asarray(raw), role_counts(df), variant
    )


def top_features_by_gain(booster: lgb.Booster, best_iteration: int, n: int = 15) -> list:
    """The n features with the largest total LightGBM gain: [(feature, gain), ...]."""
    gains = booster.feature_importance(importance_type="gain", iteration=best_iteration)
    pairs = sorted(zip(booster.feature_name(), gains, strict=True), key=lambda x: (-x[1], x[0]))
    return [(name, float(gain)) for name, gain in pairs[:n]]
