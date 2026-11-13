"""Role assignment: FIT, VALID, TEST, NEITHER."""

from datetime import datetime

import numpy as np
import pytest

from opsbrain import config
from opsbrain.model import splits
from opsbrain.model.settings import ROLES
from opsbrain.store.db import get_connection

CUT = datetime(2017, 10, 1)


def roles_of(split, delivered):
    return list(splits.assign_roles(split, delivered, CUT))


# ---------------------------------------------------------------- tiny fixtures


def test_fit_needs_delivery_strictly_before_fit_cut():
    from datetime import timedelta

    delivered = [CUT - timedelta(seconds=1), CUT, CUT + timedelta(days=5)]
    assert roles_of(["TRAIN"] * 3, delivered) == ["FIT", "VALID", "VALID"]


def test_delivery_exactly_at_fit_cut_is_valid():
    assert roles_of(["TRAIN"], [CUT]) == ["VALID"]


def test_test_and_neither_keep_their_split_whatever_the_delivery_time():
    early, late = datetime(2017, 1, 1), datetime(2018, 5, 1)
    assert roles_of(["TEST", "TEST"], [early, late]) == ["TEST", "TEST"]
    assert roles_of(["NEITHER", "NEITHER"], [early, late]) == ["NEITHER", "NEITHER"]


def test_roles_are_disjoint_and_complete():
    split = ["TRAIN", "TRAIN", "TEST", "NEITHER", "TRAIN"]
    delivered = [datetime(2017, 5, 1), datetime(2017, 10, 20), datetime(2018, 1, 1),
                 datetime(2017, 11, 5), datetime(2017, 9, 30, 23, 59, 59)]  # fmt: skip
    roles = roles_of(split, delivered)
    assert len(roles) == len(split)  # exactly one role per row
    assert set(roles) <= set(ROLES)
    assert roles == ["FIT", "VALID", "TEST", "NEITHER", "FIT"]


# ---------------------------------------------------------------- real data


@pytest.fixture(scope="module")
def frames():
    assert config.OLIST_FEATURES_DB.is_file(), "features are missing: run scripts/build_features.py"
    assert config.OLIST_SILVER_DB.is_file(), "silver is missing: run scripts/build_olist_silver.py"
    return {c: splits.load_frame(c) for c in ("A", "B")}


def independent_roles(checkpoint):
    """Roles worked out straight from silver (not from the frames), as {order_id: role}."""
    cut, fit_cut = config.TRAIN_CUT, config.FIT_CUT
    end = config.TEST_END_EXCLUSIVE
    q = lambda t: f"TIMESTAMP '{t:%Y-%m-%d %H:%M:%S}'"
    handed = (
        "AND o.order_delivered_carrier_date IS NOT NULL "
        "AND o.order_delivered_carrier_date >= o.order_purchase_timestamp"
        if checkpoint == "B"
        else ""
    )
    con = get_connection(config.OLIST_SILVER_DB, read_only=True)
    try:
        rows = con.execute(
            f"SELECT o.order_id, CASE "
            f"WHEN o.order_delivered_customer_date < {q(fit_cut)} THEN 'FIT' "
            f"WHEN o.order_delivered_customer_date < {q(cut)} THEN 'VALID' "
            f"WHEN o.order_purchase_timestamp >= {q(cut)} AND o.order_purchase_timestamp < {q(end)} "
            f"THEN 'TEST' ELSE 'NEITHER' END "
            "FROM orders o JOIN order_label l USING (order_id) "
            "WHERE l.label_status = 'LABELED' "
            "AND EXISTS (SELECT 1 FROM order_items i WHERE i.order_id = o.order_id) " + handed
        ).fetchall()
    finally:
        con.close()
    return dict(rows)


@pytest.mark.parametrize("checkpoint", ["A", "B"])
def test_roles_agree_with_independent_silver_computation(frames, checkpoint):
    df = frames[checkpoint]
    assert df["order_id"].is_unique
    expected = independent_roles(checkpoint)
    assert dict(zip(df["order_id"], df["role"], strict=True)) == expected


@pytest.mark.parametrize("checkpoint", ["A", "B"])
def test_role_counts_add_up_and_fit_plus_valid_is_train(frames, checkpoint):
    df = frames[checkpoint]
    counts = splits.role_counts(df)
    assert sum(counts.values()) == len(df)
    assert set(counts) == set(ROLES)
    assert counts["FIT"] > 0 and counts["VALID"] > 0
    assert counts["FIT"] + counts["VALID"] == int((df["split"] == "TRAIN").sum())
    assert counts["TEST"] == int((df["split"] == "TEST").sum())
    assert counts["NEITHER"] == int((df["split"] == "NEITHER").sum())


def test_valid_rows_were_delivered_in_october_2017(frames):
    df = frames["A"]
    valid = df[df["role"] == "VALID"]["delivered_ts"]
    assert (valid >= np.datetime64(config.FIT_CUT)).all()
    assert (valid < np.datetime64(config.TRAIN_CUT)).all()
    fit = df[df["role"] == "FIT"]["delivered_ts"]
    assert (fit < np.datetime64(config.FIT_CUT)).all()
