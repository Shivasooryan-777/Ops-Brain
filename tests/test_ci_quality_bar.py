"""Session 4.4c: the CI quality bar, computed on a small hand-written fixture (no real data).

The fixture lives in tests/fixtures/ci/ (CSV and JSON only). The expected labels and counts in it
were worked out by hand from docs/business_rules.md 6.1. Every threshold is read from
configs/quality_bar.toml; none is typed into this file. The databases are built in pytest's
temporary folder (.pytest_tmp, inside the project). Network is blocked.
"""

import csv
import json
import tomllib
from datetime import datetime
from pathlib import Path

import pytest
from support_fixtures import make_silver
from support_llm import block_network  # noqa: F401 - autouse network block
from support_timetravel import time_travel_run

from opsbrain import config
from opsbrain.model import baseline, frames
from opsbrain.model.features import build_features
from opsbrain.model.settings import feature_columns
from opsbrain.olist.labels import EXCLUSION_REASONS
from opsbrain.store.db import attach_read_only, get_connection

ROOT = config.PROJECT_ROOT
FIXTURE_DIR = ROOT / "tests" / "fixtures" / "ci"
THRESHOLDS_PATH = ROOT / "configs" / "quality_bar.toml"
THRESHOLD_KEYS = {
    "min_label_agreement",
    "min_quarantine_recall",
    "min_quarantine_precision",
    "max_honest_mismatch_rate",
    "min_leaky_detection_rate",
    "min_baseline_test_auc",
    "max_baseline_brier_ratio",
}
FIXTURE_SUFFIXES = {".csv", ".json"}
FIXTURE_MAX_BYTES = 500 * 1024
ORDER_TIME_COLUMNS = [
    "order_purchase_timestamp",
    "order_approved_at",
    "order_delivered_carrier_date",
    "order_delivered_customer_date",
    "order_estimated_delivery_date",
]
# The split dates of the fixture world (the real ones are in config; these fit the tiny world).
CUT = datetime(2017, 6, 1)
TEST_END = datetime(2017, 9, 1)
# The time-travel instant: every TRAIN and TEST order is purchased before it.
HIDE_AFTER = datetime(2017, 6, 15)


# ---------------------------------------------------------------- reading the files


def thresholds() -> dict:
    """All thresholds of configs/quality_bar.toml as one flat dict."""
    with open(THRESHOLDS_PATH, "rb") as handle:
        data = tomllib.load(handle)
    return {key: value for section in data.values() for key, value in section.items()}


def read_csv(name: str) -> list:
    with open(FIXTURE_DIR / name, encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def load_orders() -> list:
    """The fixture orders; empty cells become None and time cells become datetimes."""
    rows = []
    for raw in read_csv("orders.csv"):
        row = {key: value or None for key, value in raw.items()}
        for column in ORDER_TIME_COLUMNS:
            if row[column]:
                row[column] = datetime.fromisoformat(row[column])
        rows.append(row)
    return rows


def load_items() -> list:
    rows = []
    for raw in read_csv("order_items.csv"):
        row = dict(raw)
        row["order_item_id"] = int(row["order_item_id"])
        row["shipping_limit_date"] = datetime.fromisoformat(row["shipping_limit_date"])
        rows.append(row)
    return rows


def hand_labels() -> dict:
    """order_id -> (label_status, is_late, exclusion_reason), as written by hand."""
    late_values = {"true": True, "false": False, "": None}
    return {
        row["order_id"]: (
            row["label_status"],
            late_values[row["is_late"]],
            row["exclusion_reason"] or None,
        )
        for row in read_csv("expected_labels.csv")
    }


def hand_counts() -> dict:
    return json.loads((FIXTURE_DIR / "expected_counts.json").read_text(encoding="utf-8"))


def share(part: int, whole: int) -> float:
    assert whole > 0, "nothing to compare"
    return part / whole


# ---------------------------------------------------------------- the fixture world


class Folder:
    """Hands out database paths in one pytest temporary folder (for the time-travel helper)."""

    def __init__(self, root: Path):
        self.root = root

    def path(self, name: str) -> Path:
        return self.root / f"{name}.duckdb"


@pytest.fixture(scope="module")
def world(tmp_path_factory):
    """Silver (with the production label SQL) and features, built once from the fixture."""
    folder = Folder(tmp_path_factory.mktemp("ci_quality_bar"))
    silver, features = folder.path("silver"), folder.path("features")
    make_silver(silver, orders=load_orders(), order_items=load_items())
    build_features(silver, features)
    return {"folder": folder, "silver": silver, "features": features}


@pytest.fixture(scope="module")
def computed(world):
    """The label rows and the quarantine list that the production code wrote into silver."""
    con = get_connection(world["silver"], read_only=True)
    try:
        rows = con.execute(
            "SELECT order_id, label_status, is_late, exclusion_reason FROM order_label"
        ).fetchall()
        quarantined = con.execute("SELECT order_id FROM quarantine_order_sequence").fetchall()
    finally:
        con.close()
    labels = {order_id: (status, late, reason) for order_id, status, late, reason in rows}
    return {"labels": labels, "quarantined": {row[0] for row in quarantined}}


@pytest.fixture(scope="module")
def baseline_run(world):
    """Frames with the fixture split dates, then the naive baseline on checkpoint A."""
    con = get_connection(world["features"])
    try:
        attach_read_only(con, world["silver"], "silver")
        frames.build_frames(con, CUT, TEST_END)
        counts = frames.split_counts(con, "A")
        predictions = baseline.load_predictions(con, "A")
    finally:
        con.close()
    return {"split_counts": counts, "results": baseline.evaluate(predictions)}


def leaky_own_delivery(silver_db, features_db):
    """A deliberately LEAKY builder: its only feature is the order's OWN delivery time."""
    con = get_connection(features_db)
    try:
        attach_read_only(con, silver_db, "silver")
        con.execute(
            "CREATE OR REPLACE TABLE features_A AS SELECT order_id, "
            "order_purchase_timestamp AS checkpoint_ts, "
            "CAST(order_delivered_customer_date AS VARCHAR) AS leak_own_delivered "
            "FROM silver.orders"
        )
    finally:
        con.close()


# ---------------------------------------------------------------- the thresholds file


def test_thresholds_file_parses_and_every_value_is_a_share():
    values = thresholds()
    assert set(values) == THRESHOLD_KEYS
    for key, value in values.items():
        assert isinstance(value, float) and not isinstance(value, bool), key
        assert 0.0 <= value <= 1.0, key


def test_every_threshold_is_read_by_this_file():
    source = Path(__file__).read_text(encoding="utf-8")
    for key in THRESHOLD_KEYS:
        assert source.count(f'thresholds()["{key}"]') == 1, key


# ---------------------------------------------------------------- the fixture files


def test_fixture_is_small_and_holds_only_csv_and_json():
    files = [p for p in sorted(FIXTURE_DIR.rglob("*")) if p.is_file()]
    assert files, "the CI fixture is missing"
    assert [p.name for p in files if p.suffix not in FIXTURE_SUFFIXES] == []
    assert sum(p.stat().st_size for p in files) < FIXTURE_MAX_BYTES


def test_fixture_uses_only_made_up_ids():
    for row in load_orders():
        assert row["order_id"].startswith("ci_") and row["customer_id"].startswith("ci_")
    for row in load_items():
        for column in ("order_id", "product_id", "seller_id"):
            assert row[column].startswith("ci_"), (column, row[column])


def test_hand_written_files_agree_with_each_other():
    orders = {row["order_id"] for row in load_orders()}
    items = {row["order_id"] for row in load_items()}
    labels = hand_labels()
    counts = hand_counts()
    assert orders == items == set(labels)
    assert len(orders) == counts["orders"]
    statuses = [status for status, _, _ in labels.values()]
    assert statuses.count("LABELED") == counts["labeled"]
    assert statuses.count("EXCLUDED") == counts["excluded"]
    assert [late for _, late, _ in labels.values()].count(True) == counts["late"]
    reasons = [reason for _, _, reason in labels.values()]
    assert reasons.count("IMPOSSIBLE_SEQUENCE") == counts["impossible_sequence"]


def test_fixture_covers_every_exclusion_reason_and_both_outcomes():
    labels = hand_labels().values()
    assert {reason for _, _, reason in labels if reason} == set(EXCLUSION_REASONS)
    assert {late for _, late, _ in labels if late is not None} == {True, False}


# ---------------------------------------------------------------- QB1: late-label edge cases


def test_qb1_computed_labels_agree_with_the_hand_written_ones(computed):
    expected = hand_labels()
    assert set(computed["labels"]) == set(expected)
    agreeing = [oid for oid, label in expected.items() if computed["labels"][oid] == label]
    agreement = share(len(agreeing), len(expected))
    limit = thresholds()["min_label_agreement"]
    print(f"QB1 label agreement: {agreement:.4f} on {len(expected)} orders (min {limit})")
    disagreeing = sorted(set(expected) - set(agreeing))
    assert agreement >= limit, disagreeing


# ---------------------------------------------------------------- QB2: impossible records


def test_qb2_quarantine_recall_and_precision(computed):
    impossible = "IMPOSSIBLE_SEQUENCE"
    hand = {oid for oid, (_, _, reason) in hand_labels().items() if reason == impossible}
    found = computed["quarantined"]
    both = hand & found
    recall, precision = share(len(both), len(hand)), share(len(both), len(found))
    min_recall = thresholds()["min_quarantine_recall"]
    min_precision = thresholds()["min_quarantine_precision"]
    print(f"QB2 quarantine: {len(found)} found, recall {recall:.4f}, precision {precision:.4f}")
    assert recall >= min_recall, sorted(hand - found)
    assert precision >= min_precision, sorted(found - hand)


def test_qb2_computed_counts_equal_the_hand_counts(computed):
    counts = hand_counts()
    labels = computed["labels"].values()
    statuses = [status for status, _, _ in labels]
    assert len(computed["labels"]) == counts["orders"]
    assert statuses.count("LABELED") == counts["labeled"]
    assert statuses.count("EXCLUDED") == counts["excluded"]
    assert [late for _, late, _ in labels].count(True) == counts["late"]
    assert len(computed["quarantined"]) == counts["impossible_sequence"]


def test_qb2_no_quarantined_order_is_labeled_or_has_a_late_value(computed):
    for order_id in computed["quarantined"]:
        status, late, _ = computed["labels"][order_id]
        assert status == "EXCLUDED" and late is None, order_id


# ---------------------------------------------------------------- QB3: leakage (time travel)


@pytest.mark.parametrize("checkpoint", ["A", "B"])
def test_qb3_the_real_feature_builder_does_not_leak(world, checkpoint):
    columns = {checkpoint: feature_columns(checkpoint)}
    result = time_travel_run(
        build_features,
        world["silver"],
        world["features"],
        HIDE_AFTER,
        world["folder"],
        (checkpoint,),
        columns,
    )[checkpoint]
    rate = share(result.n_mismatches, result.n_compared)
    limit = thresholds()["max_honest_mismatch_rate"]
    print(f"QB3 honest {checkpoint}: {result.n_mismatches}/{result.n_compared} = {rate:.4f}")
    assert rate <= limit, result.examples


def test_qb3_a_deliberately_leaky_builder_is_caught(world):
    folder = world["folder"]
    full = folder.path("leaky_full")
    leaky_own_delivery(world["silver"], full)
    columns = {"A": ["order_id", "checkpoint_ts", "leak_own_delivered"]}
    result = time_travel_run(
        leaky_own_delivery, world["silver"], full, HIDE_AFTER, folder, ("A",), columns
    )["A"]
    rate = share(result.n_mismatches, result.n_compared)
    limit = thresholds()["min_leaky_detection_rate"]
    print(f"QB3 leaky A: {result.n_mismatches}/{result.n_compared} = {rate:.4f}")
    assert rate >= limit


# ---------------------------------------------------------------- QB4: baseline sanity


def test_qb4_split_counts_equal_the_hand_counts(baseline_run):
    counts = hand_counts()
    split = baseline_run["split_counts"]
    assert split["TRAIN"] == counts["train_rows"]
    assert split["TEST"] == counts["test_rows"]
    assert sum(split.values()) == counts["labeled"]


def test_qb4_baseline_ranks_the_test_orders(baseline_run):
    overall = baseline_run["results"]["overall"]
    limit = thresholds()["min_baseline_test_auc"]
    print(f"QB4 baseline TEST ROC AUC: {overall['roc_auc']:.4f} on {overall['n']} rows")
    assert overall["roc_auc"] is not None and overall["roc_auc"] >= limit


def test_qb4_baseline_beats_the_constant_train_rate(baseline_run):
    results = baseline_run["results"]
    ratio = results["overall"]["brier"] / results["reference"]["brier"]
    limit = thresholds()["max_baseline_brier_ratio"]
    print(f"QB4 baseline Brier / constant Brier: {ratio:.4f}")
    assert ratio <= limit
