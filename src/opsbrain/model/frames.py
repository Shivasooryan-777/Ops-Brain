"""Model frames: feature table + late label + time-based split.

frame_X has META_COLUMNS + FEATURES_X + is_late + split. Only LABELED orders are in a frame.
days_late, status and delivered timestamps are never put in a frame.

The split rule (rule 6.4, time-based, never random):
- TRAIN:   delivered strictly before TRAIN_CUT (only these labels were knowable at the cut).
- TEST:    purchased on or after TRAIN_CUT and before TEST_END_EXCLUSIVE.
- NEITHER: everything else. These rows stay in the frame but are never used for training or testing.
"""

from datetime import datetime

from opsbrain import config
from opsbrain.model.settings import feature_columns

SPLITS = ["TRAIN", "TEST", "NEITHER"]


def _literal(moment: datetime) -> str:
    """A SQL timestamp literal. The value is a datetime, so there is nothing to inject."""
    if not isinstance(moment, datetime):
        raise TypeError("split dates must be datetimes")
    return f"TIMESTAMP '{moment.strftime('%Y-%m-%d %H:%M:%S')}'"


def split_case_sql(cut: datetime, test_end: datetime) -> str:
    """SQL CASE for the split. Needs the silver orders table as alias `o`."""
    return (
        f"CASE WHEN o.order_delivered_customer_date < {_literal(cut)} THEN 'TRAIN' "
        f"WHEN o.order_purchase_timestamp >= {_literal(cut)} "
        f"AND o.order_purchase_timestamp < {_literal(test_end)} THEN 'TEST' "
        "ELSE 'NEITHER' END"
    )


def build_frames(con, cut: datetime | None = None, test_end: datetime | None = None) -> None:
    """Create frame_A and frame_B. `con` has silver attached as `silver`."""
    cut = cut or config.TRAIN_CUT
    test_end = test_end or config.TEST_END_EXCLUSIVE
    split = split_case_sql(cut, test_end)
    for checkpoint in ("A", "B"):
        columns = ", ".join(f"f.{c}" for c in feature_columns(checkpoint))
        con.execute(
            f"CREATE OR REPLACE TABLE frame_{checkpoint} AS "
            f"SELECT {columns}, l.is_late AS is_late, {split} AS split "
            f"FROM features_{checkpoint} f "
            "JOIN silver.order_label l ON l.order_id = f.order_id "
            "JOIN silver.orders o ON o.order_id = f.order_id "
            "WHERE l.label_status = 'LABELED' ORDER BY f.order_id"
        )


def split_counts(con, checkpoint: str) -> dict:
    """Rows per split in frame_<checkpoint>."""
    rows = con.execute(f"SELECT split, COUNT(*) FROM frame_{checkpoint} GROUP BY split").fetchall()
    counts = dict(rows)
    return {name: counts.get(name, 0) for name in SPLITS}
