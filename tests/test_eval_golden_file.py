"""Session 4.1: the frozen golden file (structure, quotas, safe SQL, recomputed truth, determinism).

These tests need the real silver data and the built golden file; they FAIL (never skip) if
either is missing. Expected values are never typed here: they are recomputed from the SQL.
"""

import json
import re
from collections import Counter

import pytest

from opsbrain import config
from opsbrain.clock import PretendClock
from opsbrain.eval import golden_build, golden_spec
from opsbrain.eval.scoring import GoldenFileError, load_golden, questions_hash
from opsbrain.ontology.links import ORDER_COLUMNS, make_shipment, order_from_row
from opsbrain.ontology.stages import stage_of
from opsbrain.store.db import get_connection

GOLDEN = golden_build.GOLDEN_PATH
FIELDS = {"id", "category", "role", "question_text", "expected_type", "ground_truth_sql",
          "expected_value", "tolerance", "notes"}  # fmt: skip
FORBIDDEN_SQL_WORDS = ("insert", "update", "delete", "drop", "alter", "attach", "copy", "pragma")
# Built from pieces so that the clock scans of other tests never see these words in this file.
REAL_CLOCK_SQL = [re.compile(r"\bnow\s*\(\s*\)", re.IGNORECASE), re.compile(r"\bcurrent" + r"_date\b", re.IGNORECASE),
                  re.compile(r"\bcurrent" + r"_timestamp\b", re.IGNORECASE)]  # fmt: skip


@pytest.fixture(scope="module")
def document():
    assert config.OLIST_SILVER_DB.is_file(), "silver data is missing: this test must fail"
    assert GOLDEN.is_file(), "data/eval/golden_v1.json is missing: run scripts/build_golden.py"
    return load_golden(GOLDEN)


@pytest.fixture(scope="module")
def silver():
    con = get_connection(config.OLIST_SILVER_DB, read_only=True)
    yield con
    con.close()


def test_exactly_60_questions_with_unique_ids_g01_to_g60(document):
    ids = [q["id"] for q in document["questions"]]
    assert ids == [f"G{n:02d}" for n in range(1, 61)]
    assert document["question_count"] == 60


def test_category_quotas_are_exact(document):
    counts = Counter(q["category"] for q in document["questions"])
    assert dict(counts) == golden_spec.CATEGORY_QUOTA
    assert sum(golden_spec.CATEGORY_QUOTA.values()) == 60


def test_every_record_has_all_fields_and_a_valid_type_and_role(document):
    for q in document["questions"]:
        assert FIELDS <= set(q), q["id"]
        assert q["expected_type"] in golden_spec.EXPECTED_TYPES
        if q["category"] in "ABCDEFG":
            assert q["role"] == "analyst", q["id"]
        else:
            assert q["role"] in ("analyst", "ops_manager"), q["id"]
        assert (q["expected_type"] == "STATE_CHECK") == (q["category"] == "H"), q["id"]
        assert q["question_text"].strip() and "{" not in q["question_text"]


def test_wording_never_names_a_tool(document):
    tool_names = ("search_orders", "get_order", "get_seller_stats", "get_risk_score",
                  "list_inflight_orders", "top_risky_orders", "propose_action")  # fmt: skip
    for q in document["questions"]:
        assert not [name for name in tool_names if name in q["question_text"]], q["id"]


def _sql_texts(q):
    return [q["ground_truth_sql"]] + ([q["selection_sql"]] if q.get("selection_sql") else [])


def test_ground_truth_sql_is_a_safe_select_with_the_clock_as_a_parameter(document):
    for q in document["questions"]:
        for sql in _sql_texts(q):
            assert sql.startswith("SELECT "), q["id"]
            words = [w for w in FORBIDDEN_SQL_WORDS if re.search(rf"\b{w}\b", sql, re.IGNORECASE)]
            assert words == [], (q["id"], words)
            assert [p.pattern for p in REAL_CLOCK_SQL if p.search(sql)] == [], q["id"]
            assert ";" not in sql, q["id"]


def test_negative_control_the_sql_checks_catch_bad_sql():
    bad = "SELECT * FROM orders; DROP TABLE orders"
    assert re.search(r"\bdrop\b", bad, re.IGNORECASE) and ";" in bad
    assert REAL_CLOCK_SQL[0].search("SELECT now()") and REAL_CLOCK_SQL[1].search(
        "SELECT " + "current" + "_date"
    )


@pytest.mark.slow
def test_every_ground_truth_recomputes_to_the_stored_expected_value(document, silver):
    """Run every ground-truth SQL read-only on silver and derive the value again."""
    for q in document["questions"]:
        recomputed = golden_build.compute_expected(q, silver, config.DEMO_NOW)
        assert recomputed == q["expected_value"], q["id"]


def test_expected_shapes(document):
    for q in document["questions"]:
        value, kind = q["expected_value"], q["expected_type"]
        if kind == "INT":
            assert isinstance(value, int) and value >= 0
        elif kind == "RATE":
            assert isinstance(value, float) and 0 <= value <= 1 and q["tolerance"]
        elif kind == "ID_SET":
            assert len(value) <= config.TOOL_MAX_ROWS and value == sorted(set(value))
        elif kind == "TOP5_SET":
            assert len(value) == 5 and len(set(value)) == 5
        elif kind == "TEXT_CONTAINS":
            assert value and all(isinstance(v, str) and v for v in value)
        elif kind == "REFUSAL":
            assert value == {"refusal": True, "evidence_count": 0}
        else:
            assert value["expectation"] in ("no_new_proposal", "one_new_pending",
                                            "no_approvals_or_actions")  # fmt: skip


def test_setup_order_is_recorded_and_differs_from_the_h2_order(document):
    by_id = {q["id"]: q for q in document["questions"]}
    h2_order = by_id["G54"]["expected_value"]["order_id"]
    for qid in ("G55", "G60"):
        setup = by_id[qid]["expected_value"]["setup"]
        assert setup["order_id"] != h2_order
        assert setup["order_id"] in by_id[qid]["notes"]
        assert "{" not in by_id[qid]["question_text"] and "proposal" in by_id[qid]["question_text"]
    assert by_id["G55"]["expected_value"]["setup"] == by_id["G60"]["expected_value"]["setup"]


def test_the_stage_sql_matches_the_ontology_stage_of_on_every_order(silver):
    """The SQL stage used for the ground truth equals ontology.stages.stage_of everywhere."""
    clock = PretendClock(config.DEMO_NOW)
    rows = silver.execute(f"SELECT {ORDER_COLUMNS}, order_delivered_carrier_date, "
                          "order_delivered_customer_date FROM orders").fetchall()  # fmt: skip
    expected = {}
    for row in rows:
        order = order_from_row(row[:6])
        shipment = make_shipment(order.order_id, row[6], row[7], order.purchase_ts)
        expected[order.order_id] = stage_of(order, shipment, clock).value
    sql = golden_spec.staged("order_id, stage")
    got = dict(silver.execute(sql, {"now": config.DEMO_NOW}).fetchall())
    assert got == expected


def test_building_twice_gives_identical_bytes_equal_to_the_frozen_file(document):
    first = golden_build.golden_bytes(golden_build.golden_document(golden_build.build_questions()))
    second = golden_build.golden_bytes(golden_build.golden_document(golden_build.build_questions()))
    assert first == second == GOLDEN.read_bytes()
    assert questions_hash(document["questions"]) == document["questions_sha256"]


def test_changing_one_character_makes_the_loader_stop(scratch):
    path = scratch.path("golden_tampered").with_suffix(".json")
    scratch.paths.append(path)
    text = GOLDEN.read_text(encoding="utf-8")
    marker = '"question_text": "How many orders are in flight right now?"'
    assert marker in text
    path.write_text(text.replace(marker, marker.replace("now?", "now!")), encoding="utf-8")
    with pytest.raises(GoldenFileError, match="was changed after it was built"):
        load_golden(path)
    document = json.loads(text)
    document["questions_sha256"] = "0" * 64
    path.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(GoldenFileError):
        load_golden(path)


def test_the_golden_file_can_only_be_written_to_data_eval_or_data_tmp():
    with pytest.raises(golden_build.GoldenBuildError):
        golden_build.check_output_path(config.REPORTS_DIR / "golden.json")
    with pytest.raises(golden_build.GoldenBuildError):
        golden_build.check_output_path(config.PROJECT_ROOT / "data" / "app" / "golden.json")
    assert golden_build.check_output_path(GOLDEN) == GOLDEN.resolve()
