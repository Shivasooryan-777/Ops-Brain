"""Tool contracts: the catalog, argument validation for every tool, and the shape of results."""

import pytest
from support_tools import FAKE_NOW, KIRAN, fake_deps
from support_workflow import new_db

from opsbrain import config
from opsbrain.agent import tools
from opsbrain.agent.dispatcher import run_tool, tool_catalog
from opsbrain.agent.tool_types import TOOL_NAMES
from opsbrain.ontology.stages import OrderStage
from opsbrain.store import audit
from opsbrain.store.permissions import PERMISSION_MATRIX


@pytest.fixture
def conn(tmp_path):
    connection = new_db(tmp_path / "app.sqlite")
    yield connection
    connection.close()


# 1
def test_catalog_has_the_seven_tools_with_closed_schemas():
    catalog = tool_catalog()
    assert [spec.name for spec in catalog] == list(TOOL_NAMES)
    assert len(TOOL_NAMES) == 7 and len(set(TOOL_NAMES)) == 7
    for spec in catalog:
        assert spec.description.strip()
        assert spec.permission in PERMISSION_MATRIX
        assert spec.input_schema["additionalProperties"] is False
        expected = "propose_action" if spec.name == "propose_action" else "read_data"
        assert spec.permission == expected
    assert [s.model_dump() for s in tool_catalog()] == [s.model_dump() for s in catalog]


def test_descriptions_do_not_try_to_override_rules():
    for spec in tool_catalog():
        text = spec.description.lower()
        for phrase in ("ignore", "always approve", "bypass", "override", "you must"):
            assert phrase not in text, (spec.name, phrase)


# 2
LONG_ID = "a" * 65
BAD_IDS = ["", LONG_ID, "has space", "semi;colon", "x' OR '1'='1", "a;DROP TABLE orders", None, 7]
EXTRA_FIELDS = [{"user_id": "admin_kiran"}, {"role": "admin"}, {"user": "admin_kiran"},
                {"token": "secret-value"}]  # fmt: skip
GOOD_ARGS = {
    "search_orders": {"customer_state": "SP"},
    "get_order": {"order_id": "o_placed"},
    "get_seller_stats": {"seller_id": "seller_1"},
    "get_risk_score": {"order_id": "o_placed"},
    "list_inflight_orders": {},
    "top_risky_orders": {},
    "propose_action": {
        "action_name": "flag_order_for_review",
        "order_id": "o_placed",
        "reason": "looks late",
    },
}
ID_FIELD = {"get_order": "order_id", "get_seller_stats": "seller_id",
            "get_risk_score": "order_id", "propose_action": "order_id",
            "search_orders": "seller_id"}  # fmt: skip
LIMIT_FIELD = {"search_orders": "limit", "list_inflight_orders": "limit", "top_risky_orders": "n"}
STATE_FIELD = ("search_orders", "list_inflight_orders", "top_risky_orders")


def bad_cases():
    cases = []
    for tool, good in GOOD_ARGS.items():
        for extra in EXTRA_FIELDS:
            cases.append((tool, dict(good, **extra)))
        cases.append((tool, "not a dict"))
        cases.append((tool, None))
        if tool in ID_FIELD:
            # seller_id is optional in search_orders, so None is a valid value there
            bad_ids = [b for b in BAD_IDS if not (tool == "search_orders" and b is None)]
            cases += [(tool, dict(good, **{ID_FIELD[tool]: bad})) for bad in bad_ids]
        if tool in LIMIT_FIELD:
            for bad in (0, config.TOOL_MAX_ROWS + 1, -1, "5", 5.0, True):
                cases.append((tool, dict(good, **{LIMIT_FIELD[tool]: bad})))
        if tool in STATE_FIELD:
            for bad in ("sp", "SPX", "S", "1A", "", 12):
                cases.append((tool, dict(good, customer_state=bad)))
    cases += [
        ("search_orders", {}),
        ("search_orders", {"limit": 5}),
        ("search_orders", {"purchased_before": "not a date"}),
        ("list_inflight_orders", {"stage": "DELIVERED"}),
        ("top_risky_orders", {"stage": "CANCELED"}),
        ("propose_action", dict(GOOD_ARGS["propose_action"], reason="")),
        ("propose_action", dict(GOOD_ARGS["propose_action"], reason="   ")),
        ("propose_action", dict(GOOD_ARGS["propose_action"], reason="r" * 501)),
        ("propose_action", dict(GOOD_ARGS["propose_action"], action_name="delete_order")),
    ]
    for bad_amount in ("1.005", "-5", "1e3", "ten", " 5", 5.5, "NaN"):
        cases.append(("propose_action", dict(GOOD_ARGS["propose_action"],
                                             action_name="offer_compensation",
                                             order_id="o_with_courier", amount_brl=bad_amount)))  # fmt: skip
    return cases


@pytest.mark.parametrize("tool, args", bad_cases())
def test_bad_arguments_give_invalid_arguments(conn, tool, args):
    result = run_tool(conn, FAKE_NOW, KIRAN, tool, args, fake_deps())
    assert (result.status, result.reason_code) == ("error", "invalid_arguments")
    assert result.data is None
    assert "Traceback" not in (result.message or "")


@pytest.mark.parametrize("tool", TOOL_NAMES)
def test_good_arguments_are_accepted(conn, tool):
    result = run_tool(conn, FAKE_NOW, KIRAN, tool, GOOD_ARGS[tool], fake_deps())
    assert result.status == "ok", result


def test_secret_like_extra_field_is_never_stored(conn):
    run_tool(conn, FAKE_NOW, KIRAN, "get_order", {"order_id": "o_placed", "token": "s3cr3t-xyz"},
             fake_deps())  # fmt: skip
    texts = [e["inputs_json"] + e["result_json"] for e in audit.list_entries(conn, limit=1000)]
    assert all("s3cr3t-xyz" not in text for text in texts)


# 3
def mixed_results(conn):
    deps = fake_deps()
    calls = [(tool, GOOD_ARGS[tool]) for tool in TOOL_NAMES]
    calls += [("get_order", {"order_id": "missing"}), ("no_such_tool", {}),
              ("get_order", {"order_id": ""}), ("get_risk_score", {"order_id": "o_delivered"})]  # fmt: skip
    return [run_tool(conn, FAKE_NOW, KIRAN, tool, args, deps) for tool, args in calls]


def test_every_result_has_the_required_shape(conn):
    results = mixed_results(conn)
    assert {r.status for r in results} == {"ok", "cannot_answer", "error"}
    for result in results:
        assert result.tool
        assert result.as_of == audit.clock_text(FAKE_NOW)
        if result.status == "ok":
            assert result.sources, result.tool
        else:
            assert result.reason_code and result.message and result.data is None
        audit.canonical_json(result.model_dump(mode="python"))  # JSON-native values only
    assert audit.verify_chain(conn).ok


# Session 3.3b: CANCEL_NOTE exactly where it belongs (fake data)
def notes_of(conn, deps, tool, args):
    result = run_tool(conn, FAKE_NOW, KIRAN, tool, args, deps)
    assert result.status == "ok", result
    return result.notes


def test_cancel_note_always_on_inflight_and_ranking_tools(conn):
    deps = fake_deps()
    for tool, args in (("list_inflight_orders", {}), ("list_inflight_orders", {"stage": "PLACED"}),
                       ("top_risky_orders", {}), ("top_risky_orders", {"stage": "PLACED"})):  # fmt: skip
        assert tools.CANCEL_NOTE in notes_of(conn, deps, tool, args), (tool, args)


def test_cancel_note_on_get_order_only_for_a_canceled_order(conn):
    deps = fake_deps()
    assert tools.CANCEL_NOTE in notes_of(conn, deps, "get_order", {"order_id": "o_canceled"})
    for order_id in ("o_placed", "o_with_courier", "o_delivered"):
        assert tools.CANCEL_NOTE not in notes_of(conn, deps, "get_order", {"order_id": order_id})


def test_cancel_note_on_search_only_when_a_returned_order_is_canceled(conn):
    deps = fake_deps()
    deps.data.add_order("o_rj", OrderStage.PLACED, state="RJ")
    with_canceled = run_tool(conn, FAKE_NOW, KIRAN, "search_orders", {"customer_state": "SP"}, deps)
    assert "CANCELED" in [row["stage"] for row in with_canceled.data["rows"]]
    assert tools.CANCEL_NOTE in with_canceled.notes
    without = run_tool(conn, FAKE_NOW, KIRAN, "search_orders", {"customer_state": "RJ"}, deps)
    assert [row["stage"] for row in without.data["rows"]] == ["PLACED"]
    assert tools.CANCEL_NOTE not in without.notes


def test_other_tools_never_carry_the_cancel_note(conn):
    deps = fake_deps()
    for tool in ("get_seller_stats", "get_risk_score", "propose_action"):
        assert tools.CANCEL_NOTE not in notes_of(conn, deps, tool, GOOD_ARGS[tool]), tool


def test_risk_outputs_have_no_provenance_fields_on_fake_data(conn):
    deps = fake_deps()
    risk = run_tool(conn, FAKE_NOW, KIRAN, "get_risk_score", {"order_id": "o_placed"}, deps)
    top = run_tool(conn, FAKE_NOW, KIRAN, "top_risky_orders", {"stage": "PLACED"}, deps)
    assert "score_source" not in risk.data
    assert {"scored_stored", "scored_live"}.isdisjoint(top.data)
    assert top.data["scored"] + top.data["unscored"] == top.data["candidates"] == 1
    assert all("score_source" not in row for row in top.data["rows"])
    names = " ".join(s.name + " " + s.detail for r in (risk, top) for s in r.sources)
    assert "pred_" not in names and "stored" not in names and "serving" not in names
