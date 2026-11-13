"""Evaluation tables: partitions, hand-computed metrics, the common-set filter, the predictions DB."""

from datetime import datetime

import numpy as np
import pandas as pd
import pytest

from opsbrain import config
from opsbrain.model import evaluate, metrics
from opsbrain.model.settings import ROLES
from opsbrain.store.db import get_connection


def make_ev(n=400, seed=7, start=datetime(2017, 11, 1), ids=None):
    """A tiny evaluation frame: TEST rows over three months plus some non-TEST rows."""
    rng = np.random.default_rng(seed)
    days = rng.integers(0, 90, n)
    purchase = pd.to_datetime(start) + pd.to_timedelta(days, unit="D")
    p = rng.uniform(0.01, 0.3, n)
    return pd.DataFrame({
        "order_id": ids if ids is not None else [f"o{i}" for i in range(n)],
        "purchase_ts": purchase,
        "role": ["TEST"] * (n - 40) + ["FIT"] * 20 + ["NEITHER"] * 20,
        "is_late": (rng.random(n) < p).astype(int),
        "p_raw": p, "p_static": np.clip(p * 1.5, 0, 1), "p_rolling": np.nan,
        "p_base": rng.uniform(0.0, 0.2, n),
        "seller_n_prior": rng.choice([0, 1, 9, 10, 49, 50, 300], n),
    })  # fmt: skip


def test_per_month_rows_add_up_to_the_test_size():
    ev = make_ev()
    rows = evaluate.per_month(ev)
    assert sum(r["n"] for r in rows) == int((ev["role"] == "TEST").sum())
    assert [r["month"] for r in rows] == sorted(r["month"] for r in rows)
    for r in rows:  # each month's numbers are right
        t = ev[(ev["role"] == "TEST") & (ev["purchase_ts"].dt.strftime("%Y-%m") == r["month"])]
        assert r["observed"] == pytest.approx(t["is_late"].mean())
        assert r["mean_raw"] == pytest.approx(t["p_raw"].mean())


def test_history_buckets_partition_the_test_rows_exactly():
    ev = make_ev()
    rows = evaluate.by_history_bucket(ev)
    assert [r["bucket"] for r in rows] == ["0 (new seller)", "1-9", "10-49", "50+"]
    assert sum(r["n"] for r in rows) == int((ev["role"] == "TEST").sum())
    t = ev[ev["role"] == "TEST"]
    assert rows[0]["n"] == int((t["seller_n_prior"] == 0).sum())  # new sellers on their own line
    assert rows[1]["n"] == int(t["seller_n_prior"].between(1, 9).sum())
    assert rows[2]["n"] == int(t["seller_n_prior"].between(10, 49).sum())
    assert rows[3]["n"] == int((t["seller_n_prior"] >= 50).sum())


def test_bucket_boundaries():
    names = {n: evaluate.history_bucket(n) for n in (0, 1, 9, 10, 49, 50, 1000)}
    assert names == {0: "0 (new seller)", 1: "1-9", 9: "1-9", 10: "10-49", 49: "10-49",
                     50: "50+", 1000: "50+"}  # fmt: skip
    with pytest.raises(ValueError):
        evaluate.history_bucket(-1)


def test_metrics_on_a_tiny_case_by_hand():
    y, p = [0, 0, 1, 1], [0.1, 0.2, 0.8, 0.9]
    m = metrics.full_metrics(y, p, 2)
    assert m["n"] == 4 and m["late_rate"] == 0.5
    assert m["roc_auc"] == pytest.approx(1.0) and m["pr_auc"] == pytest.approx(1.0)
    assert m["brier"] == pytest.approx((0.01 + 0.04 + 0.04 + 0.01) / 4)
    expected_ll = -(np.log(0.9) + np.log(0.8) + np.log(0.8) + np.log(0.9)) / 4
    assert m["log_loss"] == pytest.approx(expected_ll)
    # ECE with 2 bins: (2/4)|0.15-0| + (2/4)|0.85-1| = 0.075 + 0.075
    assert m["ece"] == pytest.approx(0.15)


def test_common_set_filter_returns_exactly_the_ids_in_both_frames():
    ev_a = make_ev(ids=[f"o{i}" for i in range(400)])
    ev_b = make_ev(ids=[f"o{i}" for i in range(50, 450)], seed=8)
    expected = (set(ev_a[ev_a["role"] == "TEST"]["order_id"])
                & set(ev_b[ev_b["role"] == "TEST"]["order_id"]))  # fmt: skip
    got = evaluate.common_ids(ev_a, ev_b)
    assert got == expected and 0 < len(got) < 360
    comparison = evaluate.common_comparison(ev_a, ev_b, 0.05, 0.05)
    assert comparison["n"] == len(expected)
    assert comparison["A"]["raw"]["n"] == len(expected) == comparison["B"]["raw"]["n"]


def test_sanity_guard_triggers_above_point_nine_only():
    evaluate.check_sanity("A", 0.9)  # exactly 0.90 is allowed
    evaluate.check_sanity("A", None)
    with pytest.raises(evaluate.LeakageSuspected):
        evaluate.check_sanity("A", 0.91)


# ---------------------------------------------------------------- the real predictions database


@pytest.fixture(scope="module")
def pred_con():
    assert config.OLIST_PREDICTIONS_DB.is_file(), "predictions missing: run scripts/train_models.py"
    con = get_connection(config.OLIST_PREDICTIONS_DB, read_only=True)
    features = get_connection(config.OLIST_FEATURES_DB, read_only=True)
    yield con, features
    con.close()
    features.close()


@pytest.mark.parametrize("checkpoint", ["A", "B"])
def test_predictions_tables_match_the_frames(pred_con, checkpoint):
    con, features = pred_con
    n_pred = con.execute(f"SELECT COUNT(*) FROM pred_{checkpoint}").fetchone()[0]
    n_frame = features.execute(f"SELECT COUNT(*) FROM frame_{checkpoint}").fetchone()[0]
    assert n_pred == n_frame
    assert (
        con.execute(f"SELECT COUNT(DISTINCT order_id) FROM pred_{checkpoint}").fetchone()[0]
        == n_pred
    )
    roles = {r[0] for r in con.execute(f"SELECT DISTINCT role FROM pred_{checkpoint}").fetchall()}
    assert roles == set(ROLES)
    cols = [d[0] for d in con.execute(f"SELECT * FROM pred_{checkpoint}").description]
    assert cols == ["order_id", "checkpoint_ts", "purchase_ts", "role", "is_late", "p_raw",
                    "p_static", "p_rolling", "rolling_fallback"]  # fmt: skip
    bad = con.execute(
        f"SELECT COUNT(*) FROM pred_{checkpoint} WHERE p_raw NOT BETWEEN 0 AND 1 "
        "OR p_static NOT BETWEEN 0 AND 1 OR p_raw IS NULL OR p_static IS NULL"
    ).fetchone()[0]
    assert bad == 0


@pytest.mark.parametrize("checkpoint", ["A", "B"])
def test_rolling_is_defined_only_for_test_rows_from_december(pred_con, checkpoint):
    con, _ = pred_con
    t = f"pred_{checkpoint}"
    start = config.TRAIN_CUT.replace(month=12)  # 2017-12-01
    defined = con.execute(f"SELECT role, purchase_ts, rolling_fallback FROM {t} "
                          "WHERE p_rolling IS NOT NULL").df()  # fmt: skip
    assert set(defined["role"]) == {"TEST"}
    assert (defined["purchase_ts"] >= pd.Timestamp(start)).all()
    assert defined["rolling_fallback"].notna().all()
    expected = con.execute(
        f"SELECT COUNT(*) FROM {t} WHERE role = 'TEST' AND purchase_ts >= ?", [start]
    ).fetchone()[0]
    assert len(defined) == expected
    stray = con.execute(f"SELECT COUNT(*) FROM {t} WHERE p_rolling IS NULL "
                        "AND rolling_fallback IS NOT NULL").fetchone()[0]  # fmt: skip
    assert stray == 0
