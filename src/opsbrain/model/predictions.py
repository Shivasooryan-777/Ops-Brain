"""The predictions database: pred_A and pred_B, one row per frame row.

These tables are for evaluation and for Session 2.4. FIT rows are IN-SAMPLE for the model and
VALID rows are in-sample for the calibrator, so every row carries its role.
"""

from pathlib import Path

import pandas as pd

from opsbrain import config
from opsbrain.clean.pipeline import check_output_path
from opsbrain.store.db import get_connection

PRED_COLUMNS = [
    "order_id", "checkpoint_ts", "purchase_ts", "role", "is_late",
    "p_raw", "p_static", "p_rolling", "rolling_fallback",
]  # fmt: skip


def make_pred_frame(df, scored, p_rolling, rolling_fallback) -> pd.DataFrame:
    """Join the frame rows with their probabilities. p_rolling / fallback are NaN/None if undefined."""
    out = pd.DataFrame(
        {
            "order_id": df["order_id"],
            "checkpoint_ts": df["checkpoint_ts"],
            "purchase_ts": df["purchase_ts"],
            "role": df["role"],
            "is_late": df["is_late"].astype(int),
            "p_raw": scored["p_raw"],
            "p_static": scored["p_static"],
            "p_rolling": p_rolling,
            "rolling_fallback": rolling_fallback.astype("boolean"),
        }
    )
    return out[PRED_COLUMNS]


def write_prediction_tables(pred_by_checkpoint: dict, db_path=None) -> Path:
    """Write pred_A and pred_B (replacing them). NaN in p_rolling is stored as NULL."""
    path = check_output_path(db_path or config.OLIST_PREDICTIONS_DB)
    con = get_connection(path)
    try:
        for checkpoint, frame in pred_by_checkpoint.items():
            con.register("incoming", frame)
            con.execute(
                f"CREATE OR REPLACE TABLE pred_{checkpoint} AS SELECT order_id, checkpoint_ts, "
                "purchase_ts, role, is_late, p_raw, p_static, "
                "CASE WHEN isnan(p_rolling) THEN NULL ELSE p_rolling END AS p_rolling, "
                "CAST(rolling_fallback AS BOOLEAN) AS rolling_fallback "
                "FROM incoming ORDER BY order_id"
            )
            con.unregister("incoming")
    finally:
        con.close()
    return path


# ---------------------------------------------------------------- variant v2 (Session 2.3b)

PRED_COLUMNS_V2 = PRED_COLUMNS + ["p_rolling_r2", "rolling_r2_fallback"]


def make_pred_frame_v2(df, scored, rolling, r2) -> pd.DataFrame:
    """v2 predictions: the v1 columns plus the R2 (intercept-only rolling) probability and flag.

    `rolling` and `r2` are (probability Series, fallback Series) pairs; NaN / None where undefined.
    """
    out = make_pred_frame(df, scored, rolling[0], rolling[1])
    out["p_rolling_r2"] = r2[0]
    out["rolling_r2_fallback"] = r2[1].astype("boolean")
    return out[PRED_COLUMNS_V2]


def write_v2_prediction_tables(pred_by_checkpoint: dict, db_path=None) -> Path:
    """Add pred_A_v2 and pred_B_v2 to the predictions database. v1 tables are never touched."""
    path = check_output_path(db_path or config.OLIST_PREDICTIONS_DB)
    con = get_connection(path)
    try:
        for checkpoint, frame in pred_by_checkpoint.items():
            con.register("incoming", frame)
            con.execute(
                f"CREATE OR REPLACE TABLE pred_{checkpoint}_v2 AS SELECT order_id, checkpoint_ts, "
                "purchase_ts, role, is_late, p_raw, p_static, "
                "CASE WHEN isnan(p_rolling) THEN NULL ELSE p_rolling END AS p_rolling, "
                "CAST(rolling_fallback AS BOOLEAN) AS rolling_fallback, "
                "CASE WHEN isnan(p_rolling_r2) THEN NULL ELSE p_rolling_r2 END AS p_rolling_r2, "
                "CAST(rolling_r2_fallback AS BOOLEAN) AS rolling_r2_fallback "
                "FROM incoming ORDER BY order_id"
            )
            con.unregister("incoming")
    finally:
        con.close()
    return path
