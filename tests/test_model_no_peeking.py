"""No peeking at the TEST and NEITHER rows (real data; these FAIL, not skip, if data is missing).

(a) the same seed gives identical results; (b) scrambling every TEST and NEITHER label changes
nothing that is fitted or chosen; (c) a rolling calibrator never reads labels delivered on or
after its month starts.
"""

import numpy as np
import pytest

from opsbrain import config
from opsbrain.model import calibrate, splits, train

SCRAMBLE_SEED = 20261113


def scramble_labels(df, mask):
    """A copy of df in which the labels of the masked rows are randomly flipped (fixed seed)."""
    flipped = df.copy()
    rng = np.random.default_rng(SCRAMBLE_SEED)
    flip = rng.random(len(df)) < 0.5
    change = mask.to_numpy() & flip
    flipped.loc[change, "is_late"] = 1 - flipped.loc[change, "is_late"]
    assert (flipped["is_late"] != df["is_late"]).sum() > 1000  # the scrambling really happened
    return flipped


@pytest.fixture(scope="module")
def frames():
    assert config.OLIST_FEATURES_DB.is_file(), "features are missing: run scripts/build_features.py"
    assert config.OLIST_SILVER_DB.is_file(), "silver is missing: run scripts/build_olist_silver.py"
    return {c: splits.load_frame(c) for c in ("A", "B")}


@pytest.fixture(scope="module")
def trained(frames):
    """Original results for A and B, and results trained with scrambled TEST/NEITHER labels."""
    out = {}
    for cp in ("A", "B"):
        df = frames[cp]
        outside = df["role"].isin(["TEST", "NEITHER"])
        out[cp] = {
            "orig": train.train_checkpoint(df, cp),
            "scrambled": train.train_checkpoint(scramble_labels(df, outside), cp),
        }
    out["A"]["again"] = train.train_checkpoint(frames["A"], "A")
    return out


def model_text(result):
    return result.booster.model_to_string(num_iteration=result.best_iteration)


def test_a_same_seed_gives_identical_predictions(trained):
    first, second = trained["A"]["orig"], trained["A"]["again"]
    assert np.array_equal(first.raw_scores, second.raw_scores)
    assert model_text(first) == model_text(second)
    assert first.best_iteration == second.best_iteration
    assert first.platt == second.platt


@pytest.mark.parametrize("checkpoint", ["A", "B"])
def test_b_scrambled_test_and_neither_labels_change_nothing(trained, frames, checkpoint):
    orig, scrambled = trained[checkpoint]["orig"], trained[checkpoint]["scrambled"]
    assert model_text(orig) == model_text(scrambled)  # the saved model text
    assert orig.best_iteration == scrambled.best_iteration  # the number of trees
    assert orig.platt == scrambled.platt  # the Platt parameters
    fit_or_valid = frames[checkpoint]["role"].isin(["FIT", "VALID"]).to_numpy()
    assert np.array_equal(orig.raw_scores[fit_or_valid], scrambled.raw_scores[fit_or_valid])


def test_b_the_scramble_test_is_not_vacuous(frames):
    """Scrambling the VALID labels MUST change the Platt parameters (so the test can fail)."""
    df = frames["A"]
    changed = train.train_checkpoint(scramble_labels(df, df["role"] == "VALID"), "A")
    reference = train.train_checkpoint(df, "A")
    assert changed.platt != reference.platt


def test_c_rolling_calibrator_ignores_labels_delivered_from_its_month_on(trained, frames):
    df = frames["A"]
    scores = df[["purchase_ts", "delivered_ts", "role", "is_late"]].assign(
        raw=trained["A"]["orig"].raw_scores
    )
    static = trained["A"]["orig"].platt
    for m_start in calibrate.rolling_months():
        original = calibrate.rolling_calibrator(scores, m_start, static)
        late = scores["delivered_ts"] >= m_start  # everything the calibrator must NOT see
        scrambled = calibrate.rolling_calibrator(scramble_labels(scores, late), m_start, static)
        assert original == scrambled, m_start


def test_c_the_rolling_test_is_not_vacuous(trained, frames):
    """Scrambling labels INSIDE the window must change the calibrator of 2018-03."""
    df = frames["A"]
    scores = df[["purchase_ts", "delivered_ts", "role", "is_late"]].assign(
        raw=trained["A"]["orig"].raw_scores
    )
    static = trained["A"]["orig"].platt
    m_start = calibrate.rolling_months()[3]  # 2018-03
    start, end = calibrate.window_bounds(m_start)
    inside = (scores["delivered_ts"] >= start) & (scores["delivered_ts"] < end)
    original = calibrate.rolling_calibrator(scores, m_start, static)
    changed = calibrate.rolling_calibrator(scramble_labels(scores, inside), m_start, static)
    assert not original.fell_back
    assert original.platt != changed.platt
