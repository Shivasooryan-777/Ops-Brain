"""Load the TEST rows of the v2 predictions for the operations evaluation (all READ-ONLY).

One table per checkpoint with: order_id, checkpoint_ts, purchase_ts, is_late, p (the static
calibrated probability p_static of the v2 prediction table), p_raw, p_base (the naive baseline
probability) and a few feature columns for the fairness and stress tables.
"""

import numpy as np
import pandas as pd

from opsbrain import config
from opsbrain.model.evaluate import baseline_predictions
from opsbrain.store.db import get_connection

# Feature columns read for context (fairness groups and the Black Friday medians).
CONTEXT_COLUMNS = {
    "A": ["customer_state", "customer_region", "promised_days"],
    "B": ["customer_state", "customer_region", "promised_days", "handover_delay_days",
          "remaining_days_to_promise"],
}  # fmt: skip


def sample_test_order_ids(checkpoint: str, n: int, seed: int | None = None) -> list:
    """A fixed-seed random sample of n TEST order ids (sorted ids, sampled without replacement)."""
    seed = config.MODEL_SEED if seed is None else seed
    con = get_connection(config.OLIST_PREDICTIONS_DB, read_only=True)
    try:
        ids = (
            con.execute(
                f"SELECT order_id FROM pred_{checkpoint}_v2 WHERE role = 'TEST' ORDER BY order_id"
            )
            .df()["order_id"]
            .to_numpy()
        )
    finally:
        con.close()
    rng = np.random.default_rng(seed)
    return [str(x) for x in ids[rng.choice(len(ids), size=n, replace=False)]]


def load_eval_table(checkpoint: str) -> pd.DataFrame:
    """TEST rows of pred_<checkpoint>_v2 joined with the naive baseline and context features."""
    if checkpoint not in ("A", "B"):
        raise ValueError(f"Unknown checkpoint: {checkpoint!r}")
    con = get_connection(config.OLIST_PREDICTIONS_DB, read_only=True)
    try:
        pred = con.execute(
            "SELECT order_id, checkpoint_ts, purchase_ts, is_late, p_raw, p_static AS p "
            f"FROM pred_{checkpoint}_v2 WHERE role = 'TEST' ORDER BY order_id"
        ).df()
    finally:
        con.close()
    columns = ", ".join(["order_id"] + CONTEXT_COLUMNS[checkpoint])
    con = get_connection(config.OLIST_FEATURES_DB, read_only=True)
    try:
        context = con.execute(f"SELECT {columns} FROM features_{checkpoint}").df()
    finally:
        con.close()
    base, _ = baseline_predictions(checkpoint)
    table = pred.merge(context, on="order_id", how="left", validate="one_to_one")
    table = table.merge(base, on="order_id", how="left", validate="one_to_one")
    for missing in ("handover_delay_days", "remaining_days_to_promise"):
        if missing not in table.columns:
            table[missing] = np.nan
    table["is_late"] = table["is_late"].astype(int)
    if table["p_base"].isna().any() or table["customer_region"].isna().any():
        raise ValueError("Some TEST rows have no baseline or no context features")
    return table.sort_values("order_id").reset_index(drop=True)
