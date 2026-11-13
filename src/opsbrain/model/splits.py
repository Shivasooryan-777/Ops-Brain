"""Roles of the frame rows: FIT, VALID, TEST, NEITHER.

- FIT     = frame split TRAIN and delivered strictly before FIT_CUT (the model is fit on these).
- VALID   = frame split TRAIN and delivered on or after FIT_CUT (early stopping + the calibrator).
- TEST    = frame split TEST (never used for any fitting or decision).
- NEITHER = frame split NEITHER (never used for training or testing).

The delivered timestamp is label-side information. It is used ONLY to assign roles. It is never
a model input (build_model_matrix refuses any column that is not a feature).
"""

from datetime import datetime

import numpy as np
import pandas as pd

from opsbrain import config
from opsbrain.model.settings import ROLES, feature_columns
from opsbrain.store.db import attach_read_only, get_connection


def assign_roles(split, delivered_ts, fit_cut: datetime | None = None) -> np.ndarray:
    """One role per row, from the frame split and the delivered timestamp."""
    fit_cut = fit_cut or config.FIT_CUT
    split = np.asarray(split, dtype=object)
    delivered = pd.to_datetime(pd.Series(delivered_ts)).to_numpy()
    is_train = split == "TRAIN"
    before_fit_cut = delivered < np.datetime64(fit_cut)
    role = np.where(is_train & before_fit_cut, "FIT", split)
    role = np.where(is_train & ~before_fit_cut, "VALID", role)
    return role


def load_frame(checkpoint: str, features_db=None, silver_db=None) -> pd.DataFrame:
    """frame_<checkpoint> plus delivered_ts and role. Both databases are opened READ-ONLY.

    Columns: META + FEATURES + is_late + split + delivered_ts + role.
    """
    con = get_connection(features_db or config.OLIST_FEATURES_DB, read_only=True)
    try:
        attach_read_only(con, silver_db or config.OLIST_SILVER_DB, "silver")
        columns = ", ".join(f"f.{c}" for c in feature_columns(checkpoint))
        df = con.execute(
            f"SELECT {columns}, f.is_late, f.split, o.order_delivered_customer_date AS delivered_ts "
            f"FROM frame_{checkpoint} f JOIN silver.orders o ON o.order_id = f.order_id "
            "ORDER BY f.order_id"
        ).df()
    finally:
        con.close()
    df["is_late"] = df["is_late"].astype(int)
    df["role"] = assign_roles(df["split"], df["delivered_ts"])
    return df


def role_counts(df: pd.DataFrame) -> dict:
    """Rows per role (all four roles are always present as keys)."""
    counts = df["role"].value_counts().to_dict()
    return {role: int(counts.get(role, 0)) for role in ROLES}
