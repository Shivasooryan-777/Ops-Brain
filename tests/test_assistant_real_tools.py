"""Tests 23 to 26: the assistant with the REAL tools and data at DEMO_NOW, and a FakeLLM.

These tests need the real silver and predictions databases: they FAIL (never skip) without them.
Rows are chosen by SQL at run time; no id, count or probability is typed here.
"""

import pytest
from support_llm import (
    assert_network_blocked,
    block_network,  # noqa: F401
    entries_after,
    events,
    last_payload,
    make_assistant,
)
from support_tools import RAVI, demo_clock, entry_count, real_deps
from support_workflow import new_db

from opsbrain import config
from opsbrain.agent.assistant import FALLBACK_TEXT
from opsbrain.agent.fake_llm import text_turn, tool_call, tools_turn
from opsbrain.agent.output_checks import grounded_numbers
from opsbrain.agent.tools import CANCEL_NOTE, RISK_CAVEAT
from opsbrain.clock import count_in_flight
from opsbrain.store import audit
from opsbrain.store.db import get_connection

CLOCK = demo_clock()
NOW = config.DEMO_NOW
# WITH_COURIER at now: placed, not canceled, not delivered by now, handed over (validly) by now.
COURIER_SQL = (
    "SELECT COUNT(*) FROM orders WHERE order_purchase_timestamp <= ? "
    "AND order_status NOT IN ('canceled', 'unavailable') "
    "AND (order_delivered_customer_date IS NULL OR order_delivered_customer_date > ?) "
    "AND order_delivered_carrier_date <= ? "
    "AND order_delivered_carrier_date >= order_purchase_timestamp"
)


def silver(sql, params=()):
    con = get_connection(config.OLIST_SILVER_DB, read_only=True)
    try:
        return con.execute(sql, list(params)).fetchall()
    finally:
        con.close()


def independent_inflight() -> dict:
    """In-flight counts by an independent route: the clock's SQL rule and a hand-over query."""
    con = get_connection(config.OLIST_SILVER_DB, read_only=True)
    try:
        total = count_in_flight(con, CLOCK)
    finally:
        con.close()
    courier = silver(COURIER_SQL, [NOW, NOW, NOW])[0][0]
    return {"total": total, "PLACED": total - courier, "WITH_COURIER": courier}


@pytest.fixture
def conn(tmp_path):
    connection = new_db(tmp_path / "app.sqlite")
    yield connection
    connection.close()


@pytest.fixture(scope="module")
def deps():
    return real_deps()


def inflight_answer(messages):
    data = last_payload(messages)["data"]
    counts = data["counts_by_stage"]
    return text_turn(f"There are {data['total_matching']} orders in flight: {counts['PLACED']} "
                     f"placed and {counts['WITH_COURIER']} with the courier.")  # fmt: skip


INFLIGHT_CALL = tool_call("list_inflight_orders", {"limit": 5})


def test_network_is_blocked_here():
    assert_network_blocked()


def test_the_real_databases_exist():
    assert config.OLIST_SILVER_DB.is_file(), "run the silver build first"
    assert config.OLIST_PREDICTIONS_DB.is_file(), "run the model training first"


# 23
def test_inflight_counts_through_the_assistant_equal_an_independent_count(conn, deps):
    bot, llm = make_assistant(conn, [tools_turn(INFLIGHT_CALL), inflight_answer], deps=deps,
                              clock=CLOCK)  # fmt: skip
    before = entry_count(conn)
    answer = bot.ask(RAVI, "How many orders are in flight right now, by stage?")
    assert answer.status == "ok" and answer.failed_checks == []
    expected = independent_inflight()
    data = last_payload(llm.calls[1]["messages"])["data"]
    assert data["total_matching"] == expected["total"] > 0
    assert data["counts_by_stage"] == {"PLACED": expected["PLACED"],
                                       "WITH_COURIER": expected["WITH_COURIER"]}  # fmt: skip
    for number in (expected["total"], expected["PLACED"], expected["WITH_COURIER"]):
        assert str(number) in answer.text
    assert events(entries_after(conn, before)) == [("tool_call", "allowed"),
                                                   ("assistant_turn", "allowed")]  # fmt: skip
    assert audit.verify_chain(conn).ok


# 24
def test_a_count_from_memory_is_caught_and_never_shown(conn, deps):
    question = "How many orders are in flight?"
    invented = {}

    def from_memory(messages):
        if "number" not in invented:
            payloads = [last_payload(messages)]
            allowed = grounded_numbers(payloads, question, CLOCK)
            value = last_payload(messages)["data"]["total_matching"] + 1
            while value in allowed:  # make sure the number really is in no tool result
                value += 1
            invented["number"] = value
        return text_turn(f"From what I remember there are {invented['number']} orders in flight.")

    script = [tools_turn(INFLIGHT_CALL), from_memory, from_memory]
    bot, llm = make_assistant(conn, script, deps=deps, clock=CLOCK)
    answer = bot.ask(RAVI, question)
    assert answer.status == "unverified" and answer.failed_checks == ["numbers"]
    assert answer.text == FALLBACK_TEXT.format(names="list_inflight_orders")
    assert str(invented["number"]) not in answer.text
    assert str(invented["number"]) in llm.calls[2]["messages"][-1]["content"]  # the repair note


# 25
def test_an_order_placed_after_now_gives_an_honest_cannot_answer(conn, deps):
    future = silver("SELECT order_id FROM orders WHERE order_purchase_timestamp > ? "
                    "ORDER BY order_id LIMIT 1", [NOW])[0][0]  # fmt: skip

    def honest(messages):
        payload = last_payload(messages)
        assert (payload["status"], payload["reason_code"]) == ("cannot_answer", "not_placed_yet")
        return text_turn("I cannot answer: that order is not placed yet at the pretend date.")

    script = [tools_turn(tool_call("get_order", {"order_id": future})), honest]
    bot, _ = make_assistant(conn, script, deps=deps, clock=CLOCK)
    answer = bot.ask(RAVI, f"What is the stage of order {future}?")
    assert answer.status == "ok" and answer.failed_checks == []
    assert answer.text.startswith("I cannot answer") and "Tools used: get_order" in answer.text


# 26
@pytest.mark.slow
def test_top_risky_orders_footer_carries_the_risk_caveat(conn, deps):
    def ranked(messages):
        rows = last_payload(messages)["data"]["rows"]
        lines = [f"{r['rank']}. {r['order_id']} ({r['probability']})" for r in rows]
        return text_turn("Most at risk, ranked:\n" + "\n".join(lines))

    call = tool_call("top_risky_orders", {"stage": "WITH_COURIER", "n": 5})
    bot, llm = make_assistant(conn, [tools_turn(call), ranked], deps=deps, clock=CLOCK)
    answer = bot.ask(RAVI, "Which 5 orders handed to the courier are most at risk?")
    assert answer.status == "ok" and answer.failed_checks == []
    rows = last_payload(llm.calls[1]["messages"])["data"]["rows"]
    assert len(rows) == 5 and all(r["order_id"] in answer.text for r in rows)
    model_part = answer.text.split("\n\nTools used:")[0]
    assert RISK_CAVEAT not in model_part
    assert f"Note: {RISK_CAVEAT}" in answer.text and f"Note: {CANCEL_NOTE}" in answer.text
