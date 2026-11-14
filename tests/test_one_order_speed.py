"""Speed of the single-order path (real data; FAILS if it is missing).

This file and scripts/benchmark_one_order.py are the ONLY files allowed to use time.perf_counter,
a stopwatch that never reads the date.
"""

import time

import numpy as np
import pytest

from opsbrain.model import ops_data, serving

SAMPLE = 200
TARGET_SECONDS = 1.0


@pytest.mark.parametrize("checkpoint", ["A", "B"])
def test_warm_95th_percentile_is_under_one_second(checkpoint):
    ids = ops_data.sample_test_order_ids(checkpoint, SAMPLE)
    serving.clear_cache()
    serving.score_order(ids[0], checkpoint)  # the cold call loads the model files
    warm = []
    for order_id in ids:
        start = time.perf_counter()
        serving.score_order(order_id, checkpoint)
        warm.append(time.perf_counter() - start)
    assert len(warm) == SAMPLE
    assert float(np.percentile(warm, 95)) < TARGET_SECONDS
