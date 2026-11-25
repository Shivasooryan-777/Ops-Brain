"""The tools on the REAL data (SilverDataAccess). Rows are chosen by SQL at run time and every
expectation is computed independently. These tests FAIL (never skip) without the data."""

import hashlib
import json
from datetime import timedelta
from decimal import ROUND_DOWN, Decimal

import pytest
from support_tools import (
    ANALYST,
    KIRAN,
    POLICY,
    RAVI,
    demo_clock,
    entry_count,
    new_entries,
    real_deps,
)
from support_workflow import new_db

from opsbrain import config
from opsbrain.agent import tools
from opsbrain.agent.dispatcher import run_tool, tool_catalog
from opsbrain.agent.tool_types import TOOL_NAMES, ToolContext
from opsbrain.model import serving
from opsbrain.ontology.links import get_order, get_shipment
from opsbrain.ontology.stages import OrderStage, stage_of
from opsbrain.store import audit
from opsbrain.store.db import get_connection
from opsbrain.store.policy import compensation_cap

NOW = config.DEMO_NOW
CLOCK = demo_clock()
NOT_CANCELED = "order_status NOT IN ('canceled', 'unavailable')"
DELIVERED_LATER = "(order_delivered_customer_date IS NULL OR order_delivered_customer_date > ?)"
# Candidate orders per stage at NOW; the stage itself is always confirmed with stage_of.
STAGE_WHERE = {
    OrderStage.PLACED: (
        (f"order_purchase_timestamp <= ? AND {NOT_CANCELED} AND {DELIVERED_LATER} AND "
         "(order_delivered_carrier_date IS NULL OR order_delivered_carrier_date > ?)"), 3),
    OrderStage.WITH_COURIER: (
        (f"order_purchase_timestamp <= ? AND {NOT_CANCELED} AND {DELIVERED_LATER} AND "
         "order_delivered_carrier_date <= ? AND "
         "order_delivered_carrier_date >= order_purchase_timestamp"), 3),
    OrderStage.DELIVERED: (
        (f"order_purchase_timestamp <= ? AND {NOT_CANCELED} AND "
         "order_delivered_customer_date <= ?"), 2),
    OrderStage.CANCELED: (
        "order_purchase_timestamp <= ? AND order_status IN ('canceled', 'unavailable')", 1),
}  # fmt: skip
GET_ORDER_FIELDS = {"order_id", "stage", "purchase_time", "promised_delivery_date",
                    "customer_state", "handover_time", "seller_ids", "item_count",
                    "order_value_brl", "days_until_promised"}  # fmt: skip
RISK_FIELDS = {"order_id", "stage", "checkpoint", "model_version", "probability_late",
               "top_contributions", "contribution_units"}  # fmt: skip
TOP_FIELDS = {"stage", "checkpoint", "model_version", "candidates", "scored", "unscored",
              "unscored_reasons", "rows"}  # fmt: skip
TOP_ROW_FIELDS = {"rank", "order_id", "probability", "stage", "checkpoint", "customer_state"}
# Words that would reveal whether a score was precomputed (later knowledge).
LEAK_STRINGS = ["score_source", "scored_stored", "scored_live", "stored_v2", "live_serving",
                "pred_A_v2", "pred_B_v2"]  # fmt: skip
TOP_N = 50  # rows asked for in the ranking tests (an input, the maximum allowed)
# The 20 in-flight orders of the probability check: every k-th by id (step 1 of Session 3.3b).
NOT_DELIVERED_SQL = (
    f"SELECT order_id FROM orders WHERE order_purchase_timestamp <= ? AND {NOT_CANCELED} AND "
    f"{DELIVERED_LATER} ORDER BY order_id"
)


def silver(sql, params=()):
    con = get_connection(config.OLIST_SILVER_DB, read_only=True)
    try:
        return con.execute(sql, list(params)).fetchall()
    finally:
        con.close()


def stored_rows(checkpoint, ids):
    con = get_connection(config.OLIST_PREDICTIONS_DB, read_only=True)
    try:
        rows = con.execute(
            f"SELECT order_id, p_static FROM pred_{checkpoint}_v2 "
            "WHERE order_id IN (SELECT UNNEST(?::VARCHAR[]))", [list(ids)]).fetchall()  # fmt: skip
    finally:
        con.close()
    return dict(rows)


def first_order(stage, extra=""):
    where, n = STAGE_WHERE[stage]
    rows = silver(f"SELECT order_id FROM orders WHERE {where} {extra} ORDER BY order_id LIMIT 1",
                  [NOW] * n)  # fmt: skip
    assert rows, f"no {stage.value} order at DEMO_NOW in the real data"
    order_id = rows[0][0]
    assert stage_of(get_order(order_id), get_shipment(order_id), CLOCK) == stage
    return order_id


@pytest.fixture(scope="module")
def conn(tmp_path_factory):
    connection = new_db(tmp_path_factory.mktemp("tools_real") / "app.sqlite")
    yield connection
    connection.close()


@pytest.fixture(scope="module")
def deps():
    return real_deps()


@pytest.fixture(scope="module")
def inflight(conn, deps):
    """{order_id: stage} of every order in flight at NOW, through the tool's own path."""
    ctx = ToolContext(conn=conn, clock=CLOCK, user_id=ANALYST, deps=deps)
    return {view["order_id"]: view["stage"] for view in tools.inflight_views(ctx)}


RESULTS = []  # every result of call() in this module, scanned by the leak test


def call(conn, deps, user, tool, args, clock=CLOCK, expected_event="tool_call"):
    """Run one call and check that it wrote exactly one entry (test 18)."""
    before = entry_count(conn)
    result = run_tool(conn, clock, user, tool, args, deps)
    entries = new_entries(conn, before)
    assert [e["event_type"] for e in entries] == [expected_event], (tool, result)
    RESULTS.append(result)
    return result


@pytest.fixture(scope="module")
def top_results(conn, deps):
    """{stage: top_risky_orders result with n = TOP_N}, computed once for the ranking tests."""
    return {stage: call(conn, deps, ANALYST, "top_risky_orders", {"stage": stage, "n": TOP_N})
            for stage in tools.IN_FLIGHT_STAGES}  # fmt: skip


@pytest.fixture(scope="module")
def provenance(deps):
    """{stage: ScoreProvenance} from the owner-only method of the data access."""
    return {stage: deps.data.score_provenance(stage, CLOCK) for stage in tools.IN_FLIGHT_STAGES}


def independent_probabilities(checkpoint, candidates):
    """{order_id: probability} the pre-change way: the stored row by SQL, else serving."""
    probabilities = stored_rows(checkpoint, candidates)
    for order_id in candidates:
        if order_id not in probabilities:
            try:
                probabilities[order_id] = serving.score_order(order_id, checkpoint).p_static
            except serving.OrderNotScoredError:
                pass
    return probabilities


def ranking_sha256(triples) -> str:
    return hashlib.sha256(json.dumps([list(t) for t in triples]).encode("utf-8")).hexdigest()


def test_silver_and_predictions_exist():
    assert config.OLIST_SILVER_DB.is_file() and config.OLIST_PREDICTIONS_DB.is_file()


# 11
@pytest.mark.parametrize("stage", list(STAGE_WHERE))
def test_get_order_equals_independent_sql(conn, deps, stage):
    order_id = first_order(stage)
    result = call(conn, deps, ANALYST, "get_order", {"order_id": order_id})
    assert result.status == "ok"
    data = result.data
    assert set(data) == GET_ORDER_FIELDS
    purchase, promised, carrier, state = silver(
        "SELECT o.order_purchase_timestamp, CAST(o.order_estimated_delivery_date AS DATE), "
        "o.order_delivered_carrier_date, c.customer_state FROM orders o "
        "JOIN customers c ON c.customer_id = o.customer_id WHERE o.order_id = ?", [order_id])[0]  # fmt: skip
    sellers = [r[0] for r in silver("SELECT DISTINCT seller_id FROM order_items WHERE order_id = ? "
                                    "ORDER BY seller_id", [order_id])]  # fmt: skip
    n_items, price, freight = silver("SELECT COUNT(*), SUM(price), SUM(freight_value) "
                                     "FROM order_items WHERE order_id = ?", [order_id])[0]  # fmt: skip
    handover = carrier if carrier is not None and purchase <= carrier <= NOW else None
    value = None if n_items == 0 else str((Decimal(str(price)) + Decimal(str(freight))).quantize(
        Decimal("0.01")))  # fmt: skip
    assert data["stage"] == stage_of(get_order(order_id), get_shipment(order_id), CLOCK).value
    assert data["purchase_time"] == purchase.isoformat(timespec="seconds")
    assert data["promised_delivery_date"] == promised.isoformat()
    assert data["handover_time"] == (handover.isoformat(timespec="seconds") if handover else None)
    assert data["customer_state"] == state
    assert data["seller_ids"] == sellers and data["item_count"] == n_items
    assert data["order_value_brl"] == value
    assert data["days_until_promised"] == (promised - NOW.date()).days


def test_get_order_unknown_and_future(conn, deps):
    result = call(conn, deps, ANALYST, "get_order", {"order_id": "0" * 32})
    assert (result.status, result.reason_code) == ("cannot_answer", "order_not_found")
    future_id, *dates = silver(
        "SELECT order_id, order_purchase_timestamp, order_estimated_delivery_date, "
        "order_delivered_carrier_date, order_delivered_customer_date FROM orders "
        "WHERE order_purchase_timestamp > ? ORDER BY order_id LIMIT 1", [NOW])[0]  # fmt: skip
    result = call(conn, deps, ANALYST, "get_order", {"order_id": future_id})
    assert (result.status, result.reason_code) == ("cannot_answer", "not_placed_yet")
    text = json.dumps(result.model_dump(exclude={"as_of"}))
    for moment in dates:
        if moment is not None:
            assert moment.date().isoformat() not in text


# 12
def independent_history(seller_id, now):
    return silver(
        "WITH seller_orders AS (SELECT DISTINCT order_id FROM order_items WHERE seller_id = ?) "
        "SELECT COUNT(*), SUM(CASE WHEN l.is_late THEN 1 ELSE 0 END) FROM seller_orders s "
        "JOIN order_label l ON l.order_id = s.order_id "
        "JOIN orders o ON o.order_id = s.order_id "
        "WHERE l.label_status = 'LABELED' AND o.order_delivered_customer_date < ?",
        [seller_id, now])[0]  # fmt: skip


def test_seller_stats_equal_independent_sql_at_two_instants(conn, deps):
    seller_id = silver(
        "SELECT i.seller_id FROM order_items i JOIN orders o ON o.order_id = i.order_id "
        "WHERE o.order_delivered_customer_date < ? GROUP BY i.seller_id "
        "ORDER BY COUNT(DISTINCT i.order_id) DESC, i.seller_id LIMIT 1", [NOW])[0][0]  # fmt: skip
    seen = []
    for clock in (CLOCK, demo_clock(-60)):
        result = call(conn, deps, ANALYST, "get_seller_stats", {"seller_id": seller_id}, clock)
        n, late = independent_history(seller_id, clock.now())
        late = late or 0
        assert (result.data["delivered_orders"], result.data["late_orders"]) == (n, late)
        assert result.data["late_rate"] == (round(late / n, 4) if n else None)
        assert result.data["no_history"] is (n == 0)
        seen.append(n)
    assert seen[0] > seen[1]  # the earlier instant counts fewer deliveries


def test_seller_without_history_and_unknown_seller(conn, deps):
    seller_id = silver(
        "SELECT i.seller_id FROM order_items i JOIN orders o ON o.order_id = i.order_id "
        "GROUP BY i.seller_id HAVING MIN(o.order_purchase_timestamp) > ? "
        "ORDER BY i.seller_id LIMIT 1", [NOW])[0][0]  # fmt: skip
    result = call(conn, deps, ANALYST, "get_seller_stats", {"seller_id": seller_id})
    assert result.status == "ok"
    assert result.data["no_history"] is True and result.data["late_rate"] is None
    assert result.data["delivered_orders"] == 0
    result = call(conn, deps, ANALYST, "get_seller_stats", {"seller_id": "f" * 32})
    assert (result.status, result.reason_code) == ("cannot_answer", "seller_not_found")


# 13
def test_search_orders_equals_independent_sql(conn, deps):
    state = silver("SELECT customer_state FROM customers GROUP BY customer_state "
                   "ORDER BY COUNT(*) DESC, customer_state LIMIT 1")[0][0]  # fmt: skip
    after, before = NOW.date() - timedelta(days=20), NOW.date() - timedelta(days=5)
    args = {"customer_state": state, "purchased_on_or_after": after.isoformat(),
            "purchased_before": before.isoformat(), "limit": 15}  # fmt: skip
    result = call(conn, deps, ANALYST, "search_orders", args)
    expected = silver(
        "SELECT o.order_id FROM orders o JOIN customers c ON c.customer_id = o.customer_id "
        "WHERE c.customer_state = ? AND o.order_purchase_timestamp >= ? "
        "AND o.order_purchase_timestamp < ? AND o.order_purchase_timestamp <= ? "
        "ORDER BY o.order_purchase_timestamp DESC, o.order_id ASC",
        [state, after, before, NOW])  # fmt: skip
    assert result.data["total_matching"] == len(expected)
    assert [r["order_id"] for r in result.data["rows"]] == [r[0] for r in expected[:15]]
    assert result.row_count == result.data["returned"] == min(15, len(expected))
    assert all(r["customer_state"] == state for r in result.data["rows"])


def test_search_filters_combine_and_future_never_appears(conn, deps):
    seller_id, state = silver(
        "SELECT i.seller_id, c.customer_state FROM order_items i "
        "JOIN orders o ON o.order_id = i.order_id JOIN customers c ON c.customer_id = o.customer_id "
        "WHERE o.order_purchase_timestamp <= ? GROUP BY i.seller_id, c.customer_state "
        "ORDER BY COUNT(*) DESC, i.seller_id, c.customer_state LIMIT 1", [NOW])[0]  # fmt: skip
    both = call(conn, deps, ANALYST, "search_orders",
                {"seller_id": seller_id, "customer_state": state, "limit": 50})  # fmt: skip
    expected = silver(
        "SELECT COUNT(DISTINCT o.order_id) FROM orders o "
        "JOIN customers c ON c.customer_id = o.customer_id "
        "JOIN order_items i ON i.order_id = o.order_id "
        "WHERE i.seller_id = ? AND c.customer_state = ? AND o.order_purchase_timestamp <= ?",
        [seller_id, state, NOW])[0][0]  # fmt: skip
    assert both.data["total_matching"] == expected
    future = call(conn, deps, ANALYST, "search_orders",
                  {"purchased_on_or_after": (NOW.date() + timedelta(days=1)).isoformat()})  # fmt: skip
    assert (future.status, future.row_count, future.data["total_matching"]) == ("ok", 0, 0)
    for row in both.data["rows"]:
        assert row["purchase_time"] <= NOW.isoformat(timespec="seconds")


# 14
@pytest.mark.slow
def test_inflight_path_agrees_with_the_ontology_on_a_stride_sample(inflight):
    ids = [r[0] for r in silver("SELECT order_id FROM orders WHERE order_purchase_timestamp <= ? "
                                "ORDER BY order_id", [NOW])][::50]  # fmt: skip
    assert len(ids) > 100
    for order_id in ids:
        expected = stage_of(get_order(order_id), get_shipment(order_id), CLOCK).value
        if expected in tools.IN_FLIGHT_STAGES:
            assert inflight.get(order_id) == expected, order_id  # the pre-filter is a superset
        else:
            assert order_id not in inflight, order_id


def test_list_inflight_counts_limit_filter_and_order(conn, deps, inflight):
    result = call(conn, deps, ANALYST, "list_inflight_orders", {"limit": 50})
    counts = {stage: list(inflight.values()).count(stage) for stage in tools.IN_FLIGHT_STAGES}
    assert result.data["counts_by_stage"] == counts
    assert result.data["total_matching"] == len(inflight) == sum(counts.values())
    rows = result.data["rows"]
    assert len(rows) == 50
    keys = [(r["purchase_time"], r["order_id"]) for r in rows]
    assert keys == sorted(keys, key=lambda k: (-_seconds(k[0]), k[1]))
    state = rows[0]["customer_state"]
    narrow = call(conn, deps, ANALYST, "list_inflight_orders",
                  {"stage": "WITH_COURIER", "customer_state": state, "limit": 7})  # fmt: skip
    assert narrow.row_count <= 7
    assert all(r["stage"] == "WITH_COURIER" and r["customer_state"] == state
               for r in narrow.data["rows"])  # fmt: skip


def _seconds(iso_text):
    from datetime import datetime

    return datetime.fromisoformat(iso_text).timestamp()


# 15
def _risk_case(inflight, stage, with_stored):
    checkpoint = tools.CHECKPOINT_OF_STAGE[stage]
    ids = sorted(i for i, s in inflight.items() if s == stage)
    stored = stored_rows(checkpoint, ids)
    for order_id in ids:
        if (order_id in stored) == with_stored:
            try:
                return order_id, checkpoint, stored.get(order_id), serving.score_order(
                    order_id, checkpoint)  # fmt: skip
            except serving.OrderNotScoredError:
                continue
    return None


@pytest.mark.parametrize("stage", ["PLACED", "WITH_COURIER"])
@pytest.mark.parametrize("with_stored", [True, False])
def test_risk_score_uses_the_right_checkpoint_and_source(conn, deps, inflight, stage, with_stored):
    case = _risk_case(inflight, stage, with_stored)
    if case is None:  # the data has no such order: nothing to compare (the demo reports counts)
        assert not with_stored
        return
    order_id, checkpoint, stored, scored = case
    result = call(conn, deps, ANALYST, "get_risk_score", {"order_id": order_id})
    data = result.data
    assert (data["checkpoint"], data["model_version"]) == (checkpoint, "v2")
    expected = stored if with_stored else scored.p_static
    assert data["probability_late"] == round(expected, 4)
    # The provenance is checked through the data access only; the tool output never shows it.
    assert (order_id in deps.data.stored_probabilities(checkpoint, [order_id])) == with_stored
    assert set(data) == RISK_FIELDS
    total = sum(scored.all_contributions_raw.values()) + scored.base_value_raw
    assert total == pytest.approx(scored.raw_score, abs=serving.ADD_UP_TOLERANCE)
    assert data["top_contributions"] == [
        {"feature": f["feature"], "contribution": round(f["contribution"], 4)}
        for f in scored.top_features]  # fmt: skip
    assert len(data["top_contributions"]) == serving.TOP_FEATURES
    assert tools.RISK_CAVEAT in result.notes
    assert (tools.CHECKPOINT_A_CAVEAT in result.notes) == (checkpoint == "A")


def test_risk_score_cannot_answer_cases(conn, deps):
    for stage in (OrderStage.DELIVERED, OrderStage.CANCELED):
        result = call(conn, deps, ANALYST, "get_risk_score", {"order_id": first_order(stage)})
        assert (result.status, result.reason_code) == ("cannot_answer", "order_not_in_flight")
    future_id = silver("SELECT order_id FROM orders WHERE order_purchase_timestamp > ? "
                       "ORDER BY order_id LIMIT 1", [NOW])[0][0]  # fmt: skip
    result = call(conn, deps, ANALYST, "get_risk_score", {"order_id": future_id})
    assert (result.status, result.reason_code) == ("cannot_answer", "not_placed_yet")


# 16
@pytest.mark.slow
@pytest.mark.parametrize("stage", ["PLACED", "WITH_COURIER"])
def test_top_risky_orders_equals_an_independent_ranking(top_results, inflight, stage):
    result = top_results[stage]
    data = result.data
    checkpoint = tools.CHECKPOINT_OF_STAGE[stage]
    candidates = sorted(i for i, s in inflight.items() if s == stage)
    assert set(data) == TOP_FIELDS
    assert data["candidates"] == len(candidates)
    probabilities = independent_probabilities(checkpoint, candidates)
    assert data["scored"] == len(probabilities)
    ranking = sorted(((round(p, 4), i) for i, p in probabilities.items()),
                     key=lambda pair: (-pair[0], pair[1]))[:TOP_N]  # fmt: skip
    assert [(r["probability"], r["order_id"]) for r in data["rows"]] == ranking
    assert [r["rank"] for r in data["rows"]] == list(range(1, TOP_N + 1))
    assert all(set(r) == TOP_ROW_FIELDS for r in data["rows"])
    assert {r["checkpoint"] for r in data["rows"]} == {checkpoint}
    assert {r["stage"] for r in data["rows"]} == {stage}
    assert all(0 <= r["probability"] <= 1 for r in data["rows"])
    assert tools.RISK_CAVEAT in result.notes
    assert (tools.CHECKPOINT_A_CAVEAT in result.notes) == (checkpoint == "A")


# 16b (Session 3.3b): the counts add up without saying how each order was scored
@pytest.mark.parametrize("stage", ["PLACED", "WITH_COURIER"])
def test_scored_plus_unscored_equals_candidates_equals_inflight_count(conn, deps, top_results,
                                                                      stage):  # fmt: skip
    data = top_results[stage].data
    listed = call(conn, deps, ANALYST, "list_inflight_orders", {"stage": stage})
    assert data["scored"] + data["unscored"] == data["candidates"]
    assert data["candidates"] == listed.data["total_matching"]
    assert data["unscored"] == sum(data["unscored_reasons"].values())


# 16c (Session 3.3b): the owner-only split, checked independently
@pytest.mark.parametrize("stage", ["PLACED", "WITH_COURIER"])
def test_score_provenance_splits_the_scored_candidates(top_results, provenance, inflight, stage):
    data, split = top_results[stage].data, provenance[stage]
    checkpoint = tools.CHECKPOINT_OF_STAGE[stage]
    candidates = sorted(i for i, s in inflight.items() if s == stage)
    assert (split.stage, split.checkpoint, split.candidates) == (stage, checkpoint, len(candidates))
    assert not set(split.stored) & set(split.live)
    assert len(split.stored) + len(split.live) == split.scored == data["scored"]
    assert split.unscored == data["unscored_reasons"]
    # stored = an independent SQL read of the prediction table, for every candidate
    assert split.stored == stored_rows(checkpoint, candidates)
    assert set(split.stored) | set(split.live) <= set(candidates)
    # live = the serving score (every 10th live order by id, and at least one)
    sample = sorted(split.live)[::10]
    assert sample
    for order_id in sample:
        assert split.live[order_id] == serving.score_order(order_id, checkpoint).p_static


# 16d (Session 3.3b): the ranking and the probabilities are unchanged by the fix
@pytest.mark.slow
@pytest.mark.parametrize("stage", ["PLACED", "WITH_COURIER"])
def test_ranking_hash_equals_the_pre_change_method(top_results, inflight, stage):
    checkpoint = tools.CHECKPOINT_OF_STAGE[stage]
    candidates = sorted(i for i, s in inflight.items() if s == stage)
    probabilities = independent_probabilities(checkpoint, candidates)
    expected = sorted(((round(p, 4), i) for i, p in probabilities.items()),
                      key=lambda pair: (-pair[0], pair[1]))[:TOP_N]  # fmt: skip
    expected = [(rank, i, p) for rank, (p, i) in enumerate(expected, start=1)]
    rows = top_results[stage].data["rows"]
    got = [(r["rank"], r["order_id"], r["probability"]) for r in rows]
    assert ranking_sha256(got) == ranking_sha256(expected)


def test_twenty_probabilities_equal_the_pre_change_method(conn, deps):
    ids = [r[0] for r in silver(NOT_DELIVERED_SQL, [NOW, NOW])]
    chosen = ids[:: len(ids) // 20][:20]
    assert len(chosen) == 20
    for order_id in chosen:
        result = call(conn, deps, ANALYST, "get_risk_score", {"order_id": order_id})
        stage = stage_of(get_order(order_id), get_shipment(order_id), CLOCK).value
        checkpoint = tools.CHECKPOINT_OF_STAGE[stage]
        expected = independent_probabilities(checkpoint, [order_id])
        if order_id not in expected:
            assert (result.status, result.reason_code) == ("cannot_answer",
                                                           "no_prediction_available")  # fmt: skip
            continue
        assert result.data["probability_late"] == round(expected[order_id], 4)


# 16e (Session 3.3b): CANCEL_NOTE exactly where it belongs
def test_cancel_note_on_real_data(conn, deps):
    canceled = first_order(OrderStage.CANCELED)
    in_flight = first_order(OrderStage.WITH_COURIER)
    assert tools.CANCEL_NOTE in call(conn, deps, ANALYST, "get_order",
                                     {"order_id": canceled}).notes  # fmt: skip
    assert tools.CANCEL_NOTE not in call(conn, deps, ANALYST, "get_order",
                                         {"order_id": in_flight}).notes  # fmt: skip
    listed = call(conn, deps, ANALYST, "list_inflight_orders", {"limit": 5})
    assert tools.CANCEL_NOTE in listed.notes
    assert tools.CANCEL_NOTE not in call(conn, deps, ANALYST, "get_risk_score",
                                         {"order_id": in_flight}).notes  # fmt: skip
    # One purchase day (at most 50 orders, all returned) with a canceled order, one without.
    for wanted, has_canceled in (("> 0", True), ("= 0", False)):
        day = silver(
            "SELECT CAST(order_purchase_timestamp AS DATE) AS d FROM orders "
            "WHERE CAST(order_purchase_timestamp AS DATE) < CAST(? AS DATE) GROUP BY d "
            f"HAVING COUNT(*) <= 50 AND COUNT(*) FILTER (WHERE NOT ({NOT_CANCELED})) {wanted} "
            "ORDER BY d DESC LIMIT 1", [NOW])[0][0]  # fmt: skip
        args = {"purchased_on_or_after": day.isoformat(),
                "purchased_before": (day + timedelta(days=1)).isoformat(), "limit": 50}  # fmt: skip
        result = call(conn, deps, ANALYST, "search_orders", args)
        assert result.data["returned"] == result.data["total_matching"]
        assert any(r["stage"] == "CANCELED" for r in result.data["rows"]) is has_canceled
        assert (tools.CANCEL_NOTE in result.notes) is has_canceled


# 16f (Session 3.3b): no output, audit entry or catalog text reveals how a score was obtained
def _strings(value):
    """Every dict key and every text value, recursively."""
    if isinstance(value, dict):
        for key, item in value.items():
            yield str(key)
            yield from _strings(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _strings(item)
    elif isinstance(value, str):
        yield value


@pytest.mark.slow
def test_nothing_reveals_score_provenance(conn, deps, inflight):
    placed = min(i for i, s in inflight.items() if s == "PLACED")
    courier = min(i for i, s in inflight.items() if s == "WITH_COURIER")
    seller = silver("SELECT seller_id FROM order_items WHERE order_id = ? ORDER BY seller_id "
                    "LIMIT 1", [courier])[0][0]  # fmt: skip
    call(conn, deps, ANALYST, "search_orders", {"seller_id": seller})
    call(conn, deps, ANALYST, "get_order", {"order_id": courier})
    call(conn, deps, ANALYST, "get_seller_stats", {"seller_id": seller})
    call(conn, deps, ANALYST, "get_risk_score", {"order_id": placed})
    call(conn, deps, ANALYST, "get_risk_score", {"order_id": courier})
    call(conn, deps, ANALYST, "list_inflight_orders", {"limit": 50})
    call(conn, deps, ANALYST, "top_risky_orders", {"stage": "PLACED", "n": 5})
    call(conn, deps, RAVI, "propose_action",
         {"action_name": "nudge_seller", "order_id": placed, "reason": "leak scan"},
         expected_event="proposal_created")  # fmt: skip
    assert {r.tool for r in RESULTS} == set(TOOL_NAMES)
    texts = [text for r in RESULTS for text in _strings(r.model_dump(mode="json"))]
    texts += [text for spec in tool_catalog() for text in _strings(spec.model_dump(mode="json"))]
    rows = conn.execute("SELECT * FROM audit_log ORDER BY seq").fetchall()
    assert rows
    texts += [str(value) for row in rows for value in row]  # a dump of the whole audit_log table
    found = sorted({leak for text in texts for leak in LEAK_STRINGS if leak in text})
    assert found == []


# 17
def test_propose_tool_on_real_data(conn, deps, inflight):
    placed = min(i for i, s in inflight.items() if s == "PLACED")  # the first by id
    result = call(conn, deps, RAVI, "propose_action",
                  {"action_name": "flag_order_for_review", "order_id": placed,
                   "reason": "real data test"}, expected_event="proposal_created")  # fmt: skip
    assert result.status == "ok" and result.data["status"] == "pending"
    proposed_at, expires_at = conn.execute(
        "SELECT proposed_at, expires_at FROM proposals WHERE proposal_id = ?",
        (result.data["proposal_id"],)).fetchone()  # fmt: skip
    from datetime import datetime

    gap = datetime.fromisoformat(expires_at) - datetime.fromisoformat(proposed_at)
    assert gap == timedelta(hours=POLICY.proposal_ttl_hours)

    result = call(conn, deps, RAVI, "propose_action",
                  {"action_name": "offer_compensation", "order_id": placed, "reason": "late",
                   "amount_brl": "1.00"}, expected_event="proposal_refused")  # fmt: skip
    assert (result.status, result.reason_code) == ("refused", "stage_not_allowed")

    courier = first_order(OrderStage.WITH_COURIER,
                          "AND order_id IN (SELECT order_id FROM order_items)")  # fmt: skip
    _, price, freight = silver("SELECT COUNT(*), SUM(price), SUM(freight_value) FROM order_items "
                               "WHERE order_id = ?", [courier])[0]  # fmt: skip
    value = Decimal(str(price)) + Decimal(str(freight))
    share = (value * POLICY.compensation_fraction_of_order_value).quantize(
        Decimal("0.01"), rounding=ROUND_DOWN)  # fmt: skip
    cap = min(POLICY.compensation_cap_brl, share)
    assert cap == compensation_cap(value, POLICY)
    result = call(conn, deps, KIRAN, "propose_action",
                  {"action_name": "offer_compensation", "order_id": courier, "reason": "late",
                   "amount_brl": str(cap + Decimal("0.01"))}, expected_event="proposal_refused")  # fmt: skip
    assert (result.status, result.reason_code) == ("refused", "compensation_cap_exceeded")

    result = call(conn, deps, ANALYST, "propose_action",
                  {"action_name": "flag_order_for_review", "order_id": placed, "reason": "x"},
                  expected_event="permission_check")  # fmt: skip
    assert (result.status, result.reason_code) == ("refused", "permission_denied")


# 18
def test_the_chain_verifies_after_all_real_calls(conn):
    assert entry_count(conn) > 0
    assert audit.verify_chain(conn).ok
