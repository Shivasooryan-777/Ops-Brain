"""As-of and safety: no tool output reveals anything later than the pretend now (except the
promised date), no customer ids / payments / reviews / zip codes, and the new code is clean."""

import json
import re
from datetime import date, datetime

import pytest
from support_tools import ANALYST, RAVI, demo_clock, real_deps
from support_workflow import new_db

from opsbrain import config
from opsbrain.agent import tools
from opsbrain.agent.asof import FUTURE_OK_FIELDS
from opsbrain.agent.dispatcher import run_tool
from opsbrain.agent.tool_types import ToolContext
from opsbrain.store.db import get_connection

DATE_TEXT = re.compile(r"\d{4}-\d{2}-\d{2}(T\d{2}:\d{2}:\d{2})?")
# (Delivery times are checked separately; delivered_orders of a seller is a past count.)
FORBIDDEN_KEY_PARTS = ("customer_id", "customer_unique_id", "review", "payment", "zip", "is_late")


def silver(sql, params=()):
    con = get_connection(config.OLIST_SILVER_DB, read_only=True)
    try:
        return con.execute(sql, list(params)).fetchall()
    finally:
        con.close()


def calls_for(clock, conn, deps):
    """One call of every tool (several for some), with rows chosen by SQL at this instant."""
    now = clock.now()
    ctx = ToolContext(conn=conn, clock=clock, user_id=ANALYST, deps=deps)
    inflight = {v["order_id"]: v["stage"] for v in tools.inflight_views(ctx)}
    placed = min(i for i, s in inflight.items() if s == "PLACED")  # the first by id
    courier = min(i for i, s in inflight.items() if s == "WITH_COURIER")
    delivered_later = silver(
        "SELECT order_id FROM orders WHERE order_purchase_timestamp <= ? "
        "AND order_status NOT IN ('canceled', 'unavailable') "
        "AND order_delivered_customer_date > ? AND order_delivered_carrier_date > ? "
        "ORDER BY order_id LIMIT 1", [now, now, now])[0][0]  # fmt: skip
    seller = silver("SELECT seller_id FROM order_items WHERE order_id = ? LIMIT 1", [courier])[0][0]
    state = silver("SELECT customer_state FROM customers GROUP BY customer_state "
                   "ORDER BY COUNT(*) DESC, customer_state LIMIT 1")[0][0]  # fmt: skip
    return [
        (ANALYST, "search_orders", {"customer_state": state, "limit": 50}),
        (ANALYST, "search_orders", {"seller_id": seller, "limit": 50}),
        (ANALYST, "get_order", {"order_id": placed}),
        (ANALYST, "get_order", {"order_id": courier}),
        (ANALYST, "get_order", {"order_id": delivered_later}),
        (ANALYST, "get_seller_stats", {"seller_id": seller}),
        (ANALYST, "get_risk_score", {"order_id": placed}),
        (ANALYST, "get_risk_score", {"order_id": courier}),
        (ANALYST, "list_inflight_orders", {"limit": 50}),
        (ANALYST, "top_risky_orders", {"stage": "PLACED", "n": 50}),
        (ANALYST, "top_risky_orders", {"stage": "WITH_COURIER", "n": 50}),
        (
            RAVI,
            "propose_action",
            {"action_name": "flag_order_for_review", "order_id": placed, "reason": "as-of test"},
        ),
    ], delivered_later


@pytest.fixture(scope="module")
def outputs(tmp_path_factory):
    """Every result at DEMO_NOW and at DEMO_NOW minus 10 days, plus the delivered-later ids."""
    deps = real_deps()
    collected, delivered_later = [], {}
    for days in (0, -10):
        clock = demo_clock(days)
        conn = new_db(tmp_path_factory.mktemp(f"asof{-days}") / "app.sqlite")
        try:
            calls, later_id = calls_for(clock, conn, deps)
            for user, tool, args in calls:
                result = run_tool(conn, clock, user, tool, args, deps)
                assert result.status == "ok", (tool, result)
                collected.append(result)
            delivered_later[days] = (later_id, run_tool(conn, clock, ANALYST, "get_order",
                                                        {"order_id": later_id}, deps))  # fmt: skip
        finally:
            conn.close()
    return collected, delivered_later


def _walk(value, key=None):
    """Yield (key, value) for every leaf, with the nearest dict key."""
    if isinstance(value, dict):
        for k, v in value.items():
            yield from _walk(v, k)
    elif isinstance(value, list):
        for item in value:
            yield from _walk(item, key)
    else:
        yield key, value


def _keys(value):
    if isinstance(value, dict):
        for k, v in value.items():
            yield k
            yield from _keys(v)
    elif isinstance(value, list):
        for item in value:
            yield from _keys(item)


def _is_later(text, as_of: datetime) -> bool:
    if "T" in text:
        return datetime.fromisoformat(text) > as_of
    return date.fromisoformat(text) > as_of.date()


# 19
def test_no_output_reveals_the_future(outputs):
    results, _ = outputs
    assert {r.tool for r in results} == set(tools_names())
    checked = 0
    for result in results:
        as_of = datetime.fromisoformat(result.as_of)
        for key, value in _walk(result.model_dump(exclude={"as_of"})):
            if not isinstance(value, str):
                continue
            for match in DATE_TEXT.finditer(value):
                checked += 1
                if _is_later(match.group(0), as_of):
                    assert key in FUTURE_OK_FIELDS, (result.tool, key, value)
    assert checked > 0


def tools_names():
    from opsbrain.agent.tool_types import TOOL_NAMES

    return TOOL_NAMES


def test_orders_delivered_after_now_show_no_delivery(outputs):
    _, delivered_later = outputs
    for order_id, result in delivered_later.values():
        assert result.status == "ok" and result.data["order_id"] == order_id
        assert result.data["handover_time"] is None  # the hand-over is also after now here
        assert result.data["stage"] == "PLACED"
        for key in _keys(result.data):
            if key not in FUTURE_OK_FIELDS:  # the promised delivery date is a promise, allowed
                assert "deliver" not in key and "late" not in key, key


# 20
def test_no_customer_payment_review_or_zip_data(outputs):
    results, _ = outputs
    customer_ids = set()
    for result in results:
        data = result.data
        for key in _keys(result.model_dump()):
            assert not any(part in key for part in FORBIDDEN_KEY_PARTS), (result.tool, key)
        if result.tool == "get_order":
            customer_ids.add(silver("SELECT customer_id FROM orders WHERE order_id = ?",
                                    [data["order_id"]])[0][0])  # fmt: skip
    text = json.dumps([r.model_dump() for r in results])
    assert customer_ids and all(cid not in text for cid in customer_ids)
    zips = {r[0] for r in silver("SELECT DISTINCT customer_zip_code_prefix FROM customers c "
                                 "JOIN orders o ON o.customer_id = c.customer_id "
                                 "WHERE o.customer_id IN (SELECT UNNEST(?::VARCHAR[]))",
                                 [sorted(customer_ids)])}  # fmt: skip
    for result in results:
        if result.tool == "get_order":
            values = [v for _, v in _walk(result.data) if isinstance(v, str)]
            assert not zips.intersection(values)


# 21
AGENT_DIR = config.PROJECT_ROOT / "src" / "opsbrain" / "agent"
SCANNED = sorted(AGENT_DIR.glob("*.py")) + [config.PROJECT_ROOT / "scripts" / "demo_tools.py"]
# Built from pieces where another test scans the tests folder for the word itself.
FORBIDDEN_TOKENS = ["datetime.now", "date.today", "time.time", "utcnow", "perf_" + "counter",
                    "CURRENT_TIMESTAMP", "CURRENT_DATE", "CURRENT_TIME", "'now'", "pickle",
                    "joblib", "uuid", "random"]  # fmt: skip
BARE_NOW_CALL = re.compile(r"(?<![.\w])now\s*\(\s*\)")  # a method clock.now() is the pretend clock
SQL_WRITES = re.compile(r"\b(INSERT|UPDATE|DELETE|CREATE|DROP|COPY)\b")
LLM_AND_TRAINING = ["anthropic", "openai", "generativeai", "groq", "langchain", "litellm",
                    "opsbrain.model.train", "opsbrain.model.features", "build_features"]  # fmt: skip


def test_scanned_files_exist():
    names = {p.name for p in SCANNED}
    assert {"tool_types.py", "data_access.py", "asof.py", "tools.py", "dispatcher.py",
            "demo_tools.py"} <= names  # fmt: skip


@pytest.mark.parametrize("path", SCANNED, ids=lambda p: p.name)
def test_new_code_is_clean(path):
    text = path.read_text(encoding="utf-8")
    assert [t for t in FORBIDDEN_TOKENS if t.lower() in text.lower()] == []
    assert BARE_NOW_CALL.search(text) is None
    assert SQL_WRITES.search(text) is None
    assert "ATTACH" not in text.upper().replace("ATTACH_READ_ONLY", "")
    assert "duckdb.connect" not in text and "import duckdb" not in text
    assert [t for t in LLM_AND_TRAINING if t in text.lower()] == []


def test_negative_control_the_scans_catch_planted_text():
    planted = "con.execute('INSERT INTO t VALUES (1)')\nx = now()\nimport random\n"
    assert SQL_WRITES.search(planted) and BARE_NOW_CALL.search(planted)
    assert "random" in [t for t in FORBIDDEN_TOKENS if t in planted]
    assert BARE_NOW_CALL.search("value = clock.now()") is None
