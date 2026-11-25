"""The single-order path must equal the batch predictions (real data; FAILS if it is missing)."""

import pytest

from opsbrain import config
from opsbrain.model import ops_data, serving
from opsbrain.store.db import get_connection

SAMPLE = 500
TOLERANCE = 1e-9


@pytest.mark.slow
@pytest.mark.parametrize("checkpoint", ["A", "B"])
def test_score_order_equals_the_stored_batch_probabilities(checkpoint):
    ids = ops_data.sample_test_order_ids(checkpoint, SAMPLE)
    assert len(set(ids)) == SAMPLE
    con = get_connection(config.OLIST_PREDICTIONS_DB, read_only=True)
    try:
        stored = (
            con.execute(
                f"SELECT order_id, p_raw, p_static FROM pred_{checkpoint}_v2 WHERE role = 'TEST'"
            )
            .df()
            .set_index("order_id")
        )
    finally:
        con.close()
    for order_id in ids:
        result = serving.score_order(order_id, checkpoint)
        assert result.p_raw == pytest.approx(stored.loc[order_id, "p_raw"], abs=TOLERANCE, rel=0)
        assert result.p_static == pytest.approx(
            stored.loc[order_id, "p_static"], abs=TOLERANCE, rel=0
        )
