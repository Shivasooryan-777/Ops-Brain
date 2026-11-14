"""Per-order explanations (real data; these tests FAIL, never skip, if the data is missing)."""

import re

import numpy as np
import pytest

from opsbrain import config
from opsbrain.model import ops_data, serving
from opsbrain.model.settings import model_features
from opsbrain.store.db import get_connection

SAMPLE = 200


def logit(p: float) -> float:
    return float(np.log(p / (1.0 - p)))


@pytest.mark.parametrize("checkpoint", ["A", "B"])
def test_contributions_add_up_and_calibration_scaling_reproduces_the_static_score(checkpoint):
    art = serving._artifacts(checkpoint)
    slope, intercept = art.platt.slope, art.platt.intercept
    features = set(model_features(checkpoint, "v2"))
    for order_id in ops_data.sample_test_order_ids(checkpoint, SAMPLE):
        r = serving.score_order(order_id, checkpoint)
        # raw log-odds: contributions + expected value = raw score
        total = sum(r.all_contributions_raw.values()) + r.base_value_raw
        assert total == pytest.approx(r.raw_score, abs=1e-6)
        # calibrated: intercept + slope x raw score = base (calibrated) + sum of calibrated contribs
        calibrated = sum(slope * c for c in r.all_contributions_raw.values())
        assert r.base_value_calibrated + calibrated == pytest.approx(logit(r.p_static), abs=1e-6)
        assert r.base_value_calibrated == pytest.approx(intercept + slope * r.base_value_raw)
        # exactly 5 features, from the v2 list, ordered by absolute contribution
        assert len(r.top_features) == serving.TOP_FEATURES == 5
        names = [f["feature"] for f in r.top_features]
        assert set(names) <= features and len(set(names)) == 5
        sizes = [abs(f["contribution"]) for f in r.top_features]
        assert sizes == sorted(sizes, reverse=True)
        largest_outside = max(abs(slope * c) for n, c in r.all_contributions_raw.items()
                              if n not in names)  # fmt: skip
        assert largest_outside <= sizes[-1] + 1e-12
        assert all(f["direction"] in ("raises risk", "lowers risk", "no effect on risk")
                   for f in r.top_features)  # fmt: skip
        assert "contribution is not cause" in r.summary


def test_serving_source_never_reads_predictions_or_outcomes():
    text = (config.PROJECT_ROOT / "src" / "opsbrain" / "model" / "serving.py").read_text(
        encoding="utf-8"
    )
    forbidden = [r"pred_[AB]", r"\bis_late\b", r"label", r"days_late", r"frame_[AB]", r"delivered"]
    found = [pattern for pattern in forbidden if re.search(pattern, text, flags=re.IGNORECASE)]
    assert found == []


def test_an_order_missing_from_the_feature_table_returns_the_typed_error():
    con = get_connection(config.OLIST_FEATURES_DB, read_only=True)
    try:
        reason = con.execute(
            "SELECT order_id, reason_code FROM feature_exclusions WHERE checkpoint = 'B' "
            "AND reason_code = 'NOT_HANDED_OVER' ORDER BY order_id LIMIT 1"
        ).fetchone()
    finally:
        con.close()
    assert reason is not None
    with pytest.raises(serving.OrderNotScoredError) as caught:
        serving.score_order(reason[0], "B")
    assert caught.value.reason_code == "NOT_HANDED_OVER"
    assert "NOT_HANDED_OVER" in str(caught.value)
    # an unknown id has no exclusion reason but is still a clear typed error, never a crash
    with pytest.raises(serving.OrderNotScoredError) as unknown:
        serving.score_order("no-such-order", "A")
    assert unknown.value.reason_code is None
    with pytest.raises(ValueError):
        serving.score_order(reason[0], "C")
