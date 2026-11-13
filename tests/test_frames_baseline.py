"""Frames, split rule, metrics and the naive baseline.

Tiny fixtures use hand-computed answers; the real-data checks compute their expected values with
independent SQL on silver (nothing is hard-coded).
"""

from datetime import datetime

import numpy as np
import pytest
from support_fixtures import item, make_silver, order

from opsbrain import config
from opsbrain.model import baseline, frames, metrics
from opsbrain.model.features import build_features
from opsbrain.model.settings import FORBIDDEN_SUBSTRINGS, feature_columns
from opsbrain.store.db import attach_read_only, get_connection

CUT = datetime(2017, 6, 1)
END = datetime(2017, 9, 1)


def build_frames_for(scratch, orders, items):
    """Silver fixture -> features -> frames. Returns an open WRITABLE connection (close it!)."""
    silver, features = scratch.path("silver"), scratch.path("features")
    make_silver(silver, orders=orders, order_items=items)
    if features.is_file():
        features.unlink()
    build_features(silver, features)
    con = get_connection(features)
    attach_read_only(con, silver, "silver")
    frames.build_frames(con, CUT, END)
    return con


# ---------------------------------------------------------------- split rule on tiny data


def split_world():
    def make(oid, purchase, delivered, promised="2017-12-01", status="delivered"):
        return order(oid, purchase, promised, status=status, carrier=purchase, delivered=delivered)

    orders = [
        make("train", "2017-05-01 10:00:00", "2017-05-20 10:00:00"),
        make("straddle", "2017-05-20 10:00:00", "2017-06-05 10:00:00"),  # delivered after the cut
        make("at_cut_delivery", "2017-05-25 10:00:00", "2017-06-01 00:00:00"),  # exactly at the cut
        make("test_first", "2017-06-01 00:00:00", "2017-06-10 10:00:00"),  # purchase exactly at cut
        make("test_last", "2017-08-31 23:59:59", "2017-09-05 10:00:00"),
        make("at_end", "2017-09-01 00:00:00", "2017-09-10 10:00:00"),  # purchase exactly at the end
        make("after_end", "2017-09-15 10:00:00", "2017-09-20 10:00:00"),
        make("not_labeled", "2017-06-02 10:00:00", None, status="shipped"),
    ]
    items = [item(o["order_id"], 1, "P1", "S1", "5.00", "1.00") for o in orders]
    return orders, items


def test_split_rule_on_tiny_fixtures(scratch):
    orders, items = split_world()
    con = build_frames_for(scratch, orders, items)
    try:
        splits = dict(con.execute("SELECT order_id, split FROM frame_A").fetchall())
        cols = [d[0] for d in con.execute("SELECT * FROM frame_A").description]
        counts = frames.split_counts(con, "A")
    finally:
        con.close()
    assert splits == {
        "train": "TRAIN",
        "straddle": "NEITHER",  # purchased before the cut, delivered after: never used
        "at_cut_delivery": "NEITHER",  # delivered exactly at the cut is NOT before the cut
        "test_first": "TEST",  # purchase exactly at the cut is in TEST
        "test_last": "TEST",
        "at_end": "NEITHER",  # purchase exactly at TEST_END_EXCLUSIVE is outside
        "after_end": "NEITHER",
    }  # the unlabeled order is not in the frame at all
    assert counts == {"TRAIN": 1, "TEST": 2, "NEITHER": 4}
    assert cols == feature_columns("A") + ["is_late", "split"]


def test_frame_has_no_label_side_columns_except_is_late_and_split(scratch):
    orders, items = split_world()
    con = build_frames_for(scratch, orders, items)
    try:
        for checkpoint in ("A", "B"):
            cols = [d[0] for d in con.execute(f"SELECT * FROM frame_{checkpoint}").description]
            assert cols == feature_columns(checkpoint) + ["is_late", "split"]
            for forbidden in ("days_late", "order_status", "status", "delivered_ts"):
                assert forbidden not in cols
    finally:
        con.close()


# ---------------------------------------------------------------- metrics, by hand


def test_metrics_perfect_ranking():
    y, p = [0, 0, 1, 1], [0.1, 0.2, 0.8, 0.9]
    assert metrics.auc(y, p) == pytest.approx(1.0)
    assert metrics.pr_auc(y, p) == pytest.approx(1.0)


def test_metrics_ties_give_auc_one_half():
    assert metrics.auc([0, 1], [0.5, 0.5]) == pytest.approx(0.5)


def test_brier_of_a_known_vector():
    # ((1 - 0.8)^2 + (0 - 0.4)^2) / 2 = (0.04 + 0.16) / 2 = 0.1
    assert metrics.brier([1, 0], [0.8, 0.4]) == pytest.approx(0.1)


def test_log_loss_by_hand_and_clipping():
    assert metrics.logloss([1, 0], [0.9, 0.1]) == pytest.approx(-np.log(0.9))
    # probabilities of exactly 0 and 1 are clipped to 0.001 / 0.999: no infinite loss
    assert metrics.logloss([1], [0.0]) == pytest.approx(-np.log(0.001))
    assert metrics.logloss([0], [1.0]) == pytest.approx(-np.log(0.001))
    assert metrics.CLIP_LOW == 0.001 and metrics.CLIP_HIGH == 0.999


def test_constant_reference_by_hand():
    ref = metrics.constant_reference([1, 0, 0, 0], 0.25)
    # Brier: ((0.75)^2 + 3 * (0.25)^2) / 4 = 0.1875
    assert ref["brier"] == pytest.approx(0.1875)
    expected_ll = -(np.log(0.25) + 3 * np.log(0.75)) / 4
    assert ref["log_loss"] == pytest.approx(expected_ll)


def test_one_class_gives_no_auc():
    assert metrics.auc([0, 0, 0], [0.1, 0.2, 0.3]) is None
    assert metrics.pr_auc([0, 0, 0], [0.1, 0.2, 0.3]) is None
    assert metrics.all_metrics([], [])["n"] == 0


# ---------------------------------------------------------------- baseline on tiny data


def baseline_world():
    def make(oid, purchase, promised, delivered):
        return order(oid, purchase, promised, carrier=purchase, delivered=delivered)

    orders = [
        make("H1", "2017-05-02 10:00:00", "2017-05-05", "2017-05-10 10:00:00"),  # late
        make("H2", "2017-05-02 10:00:00", "2017-05-30", "2017-05-20 10:00:00"),  # on time
        make("H4", "2017-05-02 10:00:00", "2017-05-20", "2017-05-28 10:00:00"),  # late
        make("H5", "2017-05-30 10:00:00", "2017-05-31", "2017-06-02 00:00:00"),  # late, after cut
        make("H6", "2017-05-30 10:00:00", "2017-06-30", "2017-06-04 10:00:00"),  # on time, later
        make("T0", "2017-05-01 10:00:00", "2017-05-30", "2017-05-25 10:00:00"),  # on time
        make("T1", "2017-06-03 10:00:00", "2017-06-20", "2017-06-10 10:00:00"),
        make("T2", "2017-06-03 10:00:00", "2017-06-20", "2017-06-12 10:00:00"),
    ]
    sellers = {"T0": "S2", "T1": "S3"}
    items = [item(o["order_id"], 1, "P1", sellers.get(o["order_id"], "S1"), "5.00", "1.00")
             for o in orders]  # fmt: skip
    return orders, items


def test_baseline_global_rate_uses_only_earlier_deliveries(scratch):
    orders, items = baseline_world()
    con = build_frames_for(scratch, orders, items)
    try:
        predictions = baseline.load_predictions(con, "A")
    finally:
        con.close()
    df = predictions.set_index("order_id")
    # TRAIN rows (delivered before 06-01): H1 late, H2, H4 late, T0 -> TRAIN late rate 2/4
    assert predictions.attrs["train_rate"] == pytest.approx(0.5)
    # T1 (new seller S3) is placed 06-03 10:00. Deliveries before that: H1, H2, H4, T0 and H5
    # (06-02) = 5 orders, 3 late -> 0.6. H6 (06-04) is LATER and must not count (else 3/6).
    assert df.loc["T1", "source"] == "global_asof"
    assert df.loc["T1", "pred"] == pytest.approx(0.6)
    # T2 (seller S1) has seller history: H1 late, H2, H4 late, H5 late -> 3/4 (H6 is later)
    assert df.loc["T2", "source"] == "seller"
    assert df.loc["T2", "pred"] == pytest.approx(0.75)
    # T0 is placed 05-01 10:00, before any delivery: no history at all -> the TRAIN rate fallback
    assert df.loc["T0", "source"] == "train_rate"
    assert df.loc["T0", "pred"] == pytest.approx(0.5)
    # the evaluation counts the fallback rows (TEST rows are T1 and T2: none needed it)
    results = baseline.evaluate(predictions)
    assert results["fallback_test"] == 0
    assert results["fallback_all"] >= 1


# ---------------------------------------------------------------- real data


@pytest.fixture(scope="module")
def real():
    assert config.OLIST_SILVER_DB.is_file(), "silver is missing: run scripts/build_olist_silver.py"
    assert config.OLIST_FEATURES_DB.is_file(), "features are missing: run scripts/build_features.py"
    con = get_connection(config.OLIST_FEATURES_DB, read_only=True)
    attach_read_only(con, config.OLIST_SILVER_DB, "silver")
    yield con
    con.close()


def silver_count(con, extra_where, extra_join=""):
    """Independent count of LABELED orders that have items, straight from silver."""
    sql = (
        "SELECT COUNT(*) FROM silver.orders o JOIN silver.order_label l USING (order_id) "
        f"{extra_join} WHERE l.label_status = 'LABELED' "
        "AND EXISTS (SELECT 1 FROM silver.order_items i WHERE i.order_id = o.order_id) "
        f"AND {extra_where}"
    )
    return con.execute(sql).fetchone()[0]


def cut_sql(moment):
    return f"TIMESTAMP '{moment:%Y-%m-%d %H:%M:%S}'"


def test_frame_a_split_counts_match_independent_silver_counts(real):
    cut, end = cut_sql(config.TRAIN_CUT), cut_sql(config.TEST_END_EXCLUSIVE)
    train = f"o.order_delivered_customer_date < {cut}"
    test = f"o.order_purchase_timestamp >= {cut} AND o.order_purchase_timestamp < {end}"
    expected = {
        "TRAIN": silver_count(real, train),
        "TEST": silver_count(real, test),
        "NEITHER": silver_count(real, f"NOT ({train}) AND NOT ({test})"),
    }
    assert frames.split_counts(real, "A") == expected
    assert sum(expected.values()) == real.execute("SELECT COUNT(*) FROM frame_A").fetchone()[0]
    assert all(n > 0 for n in expected.values())


def test_frame_b_split_counts_match_independent_silver_counts(real):
    cut, end = cut_sql(config.TRAIN_CUT), cut_sql(config.TEST_END_EXCLUSIVE)
    handed = (
        "o.order_delivered_carrier_date IS NOT NULL "
        "AND o.order_delivered_carrier_date >= o.order_purchase_timestamp"
    )
    train = f"{handed} AND o.order_delivered_customer_date < {cut}"
    test = (
        f"{handed} AND o.order_purchase_timestamp >= {cut} AND o.order_purchase_timestamp < {end}"
    )
    expected = {
        "TRAIN": silver_count(real, train),
        "TEST": silver_count(real, test),
        "NEITHER": silver_count(real, f"{handed} AND NOT ({train}) AND NOT ({test})"),
    }
    assert frames.split_counts(real, "B") == expected


@pytest.mark.parametrize("checkpoint", ["A", "B"])
def test_real_frames_have_only_is_late_and_split_as_label_columns(real, checkpoint):
    cols = [d[0] for d in real.execute(f"SELECT * FROM frame_{checkpoint}").description]
    assert cols == feature_columns(checkpoint) + ["is_late", "split"]
    # strict substring check on every column except the two allowed label-side ones
    for name in cols:
        if name in ("is_late", "split"):
            continue
        for text in FORBIDDEN_SUBSTRINGS:
            assert text not in name, f"{name} contains the forbidden text {text!r}"
    nulls = real.execute(f"SELECT COUNT(*) FROM frame_{checkpoint} WHERE is_late IS NULL")
    assert nulls.fetchone()[0] == 0
    bad = real.execute(
        f"SELECT COUNT(*) FROM frame_{checkpoint} WHERE split NOT IN ('TRAIN', 'TEST', 'NEITHER')"
    )
    assert bad.fetchone()[0] == 0


def test_train_rows_were_all_delivered_before_the_cut(real):
    late_train = real.execute(
        "SELECT COUNT(*) FROM frame_A f JOIN silver.orders o USING (order_id) "
        f"WHERE f.split = 'TRAIN' AND o.order_delivered_customer_date >= {cut_sql(config.TRAIN_CUT)}"
    ).fetchone()[0]
    assert late_train == 0
