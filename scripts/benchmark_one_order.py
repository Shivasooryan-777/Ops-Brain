"""Time the single-order scoring path.

Run with: .venv/Scripts/python scripts/benchmark_one_order.py
For 200 fixed-seed TEST orders per checkpoint it measures
  (a) the COLD time: the first call, including loading the model files;
  (b) the WARM time per order (median and 95th percentile).
Target: warm 95th percentile under 1.0 second at both checkpoints (never loosened).

This is one of the only two files allowed to use time.perf_counter (a stopwatch that never reads
the date). The numbers are printed and written to reports/olist_one_order_speed.md.
"""

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import numpy as np

from opsbrain import config
from opsbrain.model import ops_data, serving
from opsbrain.olist.summary import md_table

N_ORDERS = 200
TARGET_SECONDS = 1.0


def time_checkpoint(checkpoint: str) -> dict:
    """Cold time (first call, empty cache) and warm times (the other orders) in seconds."""
    ids = ops_data.sample_test_order_ids(checkpoint, N_ORDERS)
    serving.clear_cache()
    start = time.perf_counter()
    serving.score_order(ids[0], checkpoint)
    cold = time.perf_counter() - start
    warm = []
    for order_id in ids:
        start = time.perf_counter()
        serving.score_order(order_id, checkpoint)
        warm.append(time.perf_counter() - start)
    return {
        "checkpoint": checkpoint, "orders": len(ids), "cold": cold,
        "warm_median": float(np.median(warm)), "warm_p95": float(np.percentile(warm, 95)),
        "warm_max": float(max(warm)),
    }  # fmt: skip


def report_text(results: list) -> str:
    rows = [
        [r["checkpoint"], r["orders"], f"{r['cold']:.3f}", f"{r['warm_median']:.4f}",
         f"{r['warm_p95']:.4f}", f"{r['warm_max']:.4f}",
         "yes" if r["warm_p95"] < TARGET_SECONDS else "NO"]
        for r in results
    ]  # fmt: skip
    table = md_table(["checkpoint", "orders timed", "cold (s)", "warm median (s)",
                      "warm 95th percentile (s)", "warm max (s)", "p95 under target"], rows)  # fmt: skip
    return (
        "# One-order scoring speed\n\n"
        "Measured with a stopwatch (time.perf_counter) on fixed-seed TEST orders. COLD is the first "
        "call including loading the model files (the operating system may already hold the files "
        f"in memory). Target: warm 95th percentile under {TARGET_SECONDS:.1f} second. Timings "
        "differ a little from run to run and from computer to computer.\n\n" + table + "\n"
    )


def main() -> int:
    results = [time_checkpoint(cp) for cp in ("A", "B")]
    text = report_text(results)
    (config.REPORTS_DIR / "olist_one_order_speed.md").write_text(text, encoding="utf-8")
    print(text)
    return 0 if all(r["warm_p95"] < TARGET_SECONDS for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
