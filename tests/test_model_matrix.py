"""The model input matrix: exactly the feature list, nothing else."""

import numpy as np
import pandas as pd
import pytest

from opsbrain.legacy.settings import SYNTHETIC_COLUMNS
from opsbrain.model.settings import (
    BOOLEAN_FEATURES,
    CATEGORICAL_FEATURES,
    FEATURES_A,
    FEATURES_B,
    FEATURES_BY_CHECKPOINT,
    META_COLUMNS,
)
from opsbrain.model.train import (
    FORBIDDEN_INPUT_TEXTS,
    build_model_matrix,
    fit_category_maps,
)


def tiny_frame(checkpoint, n=4, category="x"):
    """A small frame with exactly the feature columns of the checkpoint."""
    data = {}
    for feature in FEATURES_BY_CHECKPOINT[checkpoint]:
        if feature in CATEGORICAL_FEATURES:
            data[feature] = [category] * n
        elif feature in BOOLEAN_FEATURES:
            data[feature] = [True, False] * (n // 2)
        else:
            data[feature] = [float(i) for i in range(n)]
    return pd.DataFrame(data)


@pytest.mark.parametrize("checkpoint", ["A", "B"])
def test_matrix_columns_equal_the_feature_list_exactly(checkpoint):
    df = tiny_frame(checkpoint)
    maps = fit_category_maps(df, checkpoint)
    matrix = build_model_matrix(df, checkpoint, maps)
    assert list(matrix.columns) == FEATURES_BY_CHECKPOINT[checkpoint]
    # the column order of the input does not matter: the output follows the feature list
    shuffled = df[list(reversed(df.columns))]
    assert list(build_model_matrix(shuffled, checkpoint, maps).columns) == list(matrix.columns)


@pytest.mark.parametrize(
    "extra", [META_COLUMNS[0], "checkpoint_ts", "is_late", "split", "order_status", "days_late",
              "delivered_ts", "review_score", *SYNTHETIC_COLUMNS],
)  # fmt: skip
def test_extra_columns_raise(extra):
    df = tiny_frame("A")
    maps = fit_category_maps(df, "A")
    df[extra] = 1
    with pytest.raises(ValueError):
        build_model_matrix(df, "A", maps)


def test_missing_feature_column_raises():
    df = tiny_frame("A").drop(columns=["distance_km"])
    with pytest.raises(ValueError):
        build_model_matrix(df, "A", {})


def test_b_only_columns_are_not_accepted_at_checkpoint_a():
    df = tiny_frame("B")
    maps = fit_category_maps(df, "B")
    with pytest.raises(ValueError):
        build_model_matrix(df, "A", maps)


@pytest.mark.parametrize("names", [FEATURES_A, FEATURES_B], ids=["A", "B"])
def test_no_synthetic_or_forbidden_name_among_the_inputs(names):
    assert not set(names) & set(SYNTHETIC_COLUMNS)
    assert not set(names) & set(META_COLUMNS)
    for name in names:
        for text in FORBIDDEN_INPUT_TEXTS:
            assert text not in name, (name, text)


def test_category_maps_come_from_fit_rows_only_and_unseen_values_become_missing():
    fit = tiny_frame("A", category="sp")
    other = tiny_frame("A", category="sp")
    other.loc[1, "customer_state"] = "zz"  # a category that exists only outside FIT
    maps = fit_category_maps(fit, "A")
    assert maps["customer_state"] == ["sp"]
    assert "zz" not in maps["customer_state"]
    matrix = build_model_matrix(other, "A", maps)
    codes = matrix["customer_state"].cat.codes.tolist()
    assert codes[1] == -1  # unseen -> missing
    assert codes[0] == 0
    assert list(matrix["customer_state"].cat.categories) == ["sp"]


def test_booleans_become_zero_one_and_null_stays_null():
    df = tiny_frame("A")
    df["same_state"] = [True, False, None, True]
    df.loc[2, "distance_km"] = np.nan
    matrix = build_model_matrix(df, "A", fit_category_maps(df, "A"))
    assert matrix["same_state"].tolist()[:2] == [1.0, 0.0]
    assert np.isnan(matrix["same_state"].iloc[2])  # NULL stays NULL (no imputation)
    assert np.isnan(matrix["distance_km"].iloc[2])
    assert matrix["same_state"].dtype == float


def test_category_map_values_are_sorted_text():
    df = tiny_frame("A", n=4)
    df["main_category"] = ["b", "a", "c", None]
    assert fit_category_maps(df, "A")["main_category"] == ["a", "b", "c"]
