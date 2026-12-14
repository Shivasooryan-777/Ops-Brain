"""Session 5.1: the UI service layer (src/opsbrain/ui/service.py). CI-safe: fake data access,
FakeLLM, scratch app databases in pytest's temporary folder, network blocked.

The layer adds no business logic, so these tests check that every view goes through the existing
permission, approval, audit and assistant code, logs exactly as that code logs, and shows only
its named fields.
"""

import inspect
import sqlite3

import pytest
from support_llm import block_network  # noqa: F401 - autouse network block
from support_tools import ANALYST, KIRAN, MEERA, POLICY, RAVI, fake_deps
from support_workflow import T0, at, new_db, params_for
from test_clock import find_clock_offenders
from test_eval_reports import is_ignored
from test_tool_asof_safety import FORBIDDEN_KEY_PARTS

from opsbrain import config
from opsbrain.agent.fake_llm import FakeLLM, text_turn, tool_call, tools_turn
from opsbrain.ontology.actions import ActionName
from opsbrain.ontology.stages import OrderStage
from opsbrain.store import audit, proposals
from opsbrain.store.app_db import open_app_db
from opsbrain.ui import service

ROOT = config.PROJECT_ROOT
SERVICE_FILE = ROOT / "src" / "opsbrain" / "ui" / "service.py"
NEW_FILES = [SERVICE_FILE, ROOT / "tests" / "test_ui_service.py", ROOT / "docs" / "ui_service.md",
             ROOT / "scripts" / "time_risk_table.py"]  # fmt: skip
NOBODY = "nobody_here"
COURIER_ORDER, PLACED_ORDER = "o_with_courier", "o_placed"
TTL = POLICY.proposal_ttl_hours
# Words the new files must not contain, built from pieces so this file does not match itself.
FORBIDDEN_WORDS = ("attacks" + "_v1", "attack" + "_spec", "attack" + "_build",
                   "synthetic_seller" + "_note", "seller" + "_notes", "answer" + "_key",
                   "open" + "ai", "gr" + "oq", "generative" + "ai")  # fmt: skip
SRC_ONLY_WORDS = ("experi" + "ments", "sand" + "box")


@pytest.fixture
def conn(tmp_path):
    connection = new_db(tmp_path / "app.sqlite")
    yield connection
    connection.close()


@pytest.fixture
def deps():
    return fake_deps()


def count(conn) -> int:
    return conn.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0]


def new_events(conn, before) -> list:
    return [(e["event_type"], e["outcome"], e["actor_user_id"])
            for e in audit.list_entries(conn, after_seq=before, limit=1000)]  # fmt: skip


def propose(conn, deps, user=RAVI, action=ActionName.warn_customer, order=COURIER_ORDER):
    """A pending proposal made through the existing workflow (test set-up)."""
    return proposals.propose_action(conn, at(0), user, action, params_for(action, order),
                                    deps.lookup, deps.policy)  # fmt: skip


def actions_taken(conn) -> int:
    return conn.execute("SELECT COUNT(*) FROM actions_taken").fetchone()[0]


def keys_in(value):
    """Every dict key inside a nested value."""
    if isinstance(value, dict):
        for key, item in value.items():
            yield str(key)
            yield from keys_in(item)
    elif isinstance(value, list):
        for item in value:
            yield from keys_in(item)


# ---------------------------------------------------------------- the clock


def test_demo_clock_is_the_configured_pretend_now():
    assert service.demo_clock().now() == config.DEMO_NOW == T0


def test_no_view_takes_a_role_argument():
    for name in ("risk_table", "approval_queue", "approve", "reject", "audit_view", "chat_turn",
                 "new_chat_session"):  # fmt: skip
        params = inspect.signature(getattr(service, name)).parameters
        assert not [p for p in params if "role" in p.lower()], name


# ---------------------------------------------------------------- (a) risk table


def test_risk_table_shape_and_named_fields(conn, deps):
    view = service.risk_table(conn, at(0), ANALYST, deps)
    assert view["status"] == "ok" and view["view"] == "risk_table"
    assert set(view["summary"]) == set(service.RISK_SUMMARY_FIELDS)
    assert (view["summary"]["candidates"], view["summary"]["scored"]) == (1, 1)
    assert [set(row) for row in view["rows"]] == [set(service.RISK_ROW_FIELDS)]
    assert view["rows"][0]["order_id"] == COURIER_ORDER and view["rows"][0]["rank"] == 1
    assert view["notes"] and view["as_of"] == "2017-11-27T00:00:00"


def test_risk_table_placed_stage_and_one_tool_call_log_entry(conn, deps):
    before = count(conn)
    view = service.risk_table(conn, at(0), RAVI, deps, n=5, stage="PLACED")
    assert [row["order_id"] for row in view["rows"]] == [PLACED_ORDER]
    assert new_events(conn, before) == [("tool_call", "allowed", RAVI)]


def test_risk_table_unknown_user_is_denied_and_logged(conn, deps):
    before = count(conn)
    view = service.risk_table(conn, at(0), NOBODY, deps)
    assert view["status"] == "denied" and view["rows"] == []
    assert new_events(conn, before) == [("permission_check", "denied", NOBODY)]


@pytest.mark.parametrize("n", [0, config.TOOL_MAX_ROWS + 1, "5", 2.0, True])
def test_risk_table_refuses_a_bad_n_and_never_cuts(conn, deps, n):
    view = service.risk_table(conn, at(0), ANALYST, deps, n=n)
    assert view["status"] == "error" and view["reason_code"] == "invalid_arguments"
    assert view["rows"] == []


def test_risk_table_row_cap(conn, deps):
    for i in range(config.TOOL_MAX_ROWS + 10):
        order_id = f"o_c{i:03d}"
        deps.data.add_order(order_id, OrderStage.WITH_COURIER)
        deps.data.live[order_id] = 0.5 + i / 1000
    full = service.risk_table(conn, at(0), ANALYST, deps, n=config.TOOL_MAX_ROWS)
    assert len(full["rows"]) == config.TOOL_MAX_ROWS
    assert full["summary"]["candidates"] == config.TOOL_MAX_ROWS + 11
    assert len(service.risk_table(conn, at(0), ANALYST, deps)["rows"]) == 10
    assert [row["rank"] for row in full["rows"]] == list(range(1, config.TOOL_MAX_ROWS + 1))


# ---------------------------------------------------------------- (b) approval queue


def test_queue_shape_and_pretend_hour_expiry(conn, deps):
    proposal = propose(conn, deps)
    view = service.approval_queue(conn, at(0), ANALYST)  # read_data is enough to look
    assert view["status"] == "ok" and len(view["rows"]) == 1
    row = view["rows"][0]
    assert set(row) == set(service.QUEUE_FIELDS) | {"amount_brl", "expires_in_hours",
                                                    "expiry_text"}  # fmt: skip
    assert row["proposal_id"] == proposal.proposal_id and row["amount_brl"] is None
    assert row["expires_in_hours"] == TTL
    assert row["expiry_text"] == (f"Expires in {TTL} pretend hours (at pretend time "
                                  f"{proposal.expires_at}).")  # fmt: skip


def test_queue_hours_follow_the_pretend_clock(conn, deps):
    propose(conn, deps)
    later = service.approval_queue(conn, at(hours=5, seconds=1800), RAVI)["rows"][0]
    assert later["expires_in_hours"] == TTL - 5.5
    assert later["expiry_text"].startswith(f"Expires in {TTL - 5.5:g} pretend hours")


def test_expiry_text_helpers_on_literal_values():
    clock = at(0)
    assert service.hours_until("2017-11-27T12:00:00", clock) == 12.0
    assert service.expiry_text("2017-11-27T00:00:00", clock).startswith("Expired")
    assert service.expiry_text("2017-11-26T23:00:00", clock).startswith("Expired")


def test_queue_drops_expired_proposals_and_shows_compensation_amount(conn, deps):
    propose(conn, deps, action=ActionName.offer_compensation)
    assert service.approval_queue(conn, at(0), RAVI)["rows"][0]["amount_brl"] == "10.00"
    assert service.approval_queue(conn, at(hours=TTL), RAVI)["rows"] == []


def test_queue_unknown_user_is_denied_and_logged(conn, deps):
    propose(conn, deps)
    before = count(conn)
    view = service.approval_queue(conn, at(0), NOBODY)
    assert view == {"view": "approval_queue", "status": "denied", "reason": "unknown_user",
                    "message": "Permission denied (unknown_user)."}  # fmt: skip
    assert new_events(conn, before) == [("permission_check", "denied", NOBODY)]


# ---------------------------------------------------------------- approve and reject


def test_analyst_is_denied_approve_and_it_is_logged(conn, deps):
    proposal = propose(conn, deps)
    before = count(conn)
    view = service.approve(conn, at(1), ANALYST, proposal.proposal_id, deps)
    assert view["status"] == "denied" and view["reason"] == "role_not_allowed"
    assert new_events(conn, before) == [("permission_check", "denied", ANALYST)]
    assert actions_taken(conn) == 0
    assert service.approval_queue(conn, at(1), RAVI)["rows"][0]["proposal_id"] == 1


def test_a_manager_approves_another_users_proposal(conn, deps):
    proposal = propose(conn, deps)
    before = count(conn)
    view = service.approve(conn, at(1), MEERA, proposal.proposal_id, deps)
    assert view["status"] == "ok" and view["replayed"] is False and view["action_id"] == 1
    assert view["diff"] == [{"field": "customer_warned", "before": 0, "after": 1}]
    assert new_events(conn, before) == [("action_executed", "allowed", MEERA)]
    assert service.approval_queue(conn, at(1), MEERA)["rows"] == []


@pytest.mark.parametrize("user", [RAVI, KIRAN])
def test_self_approval_is_blocked_for_every_role(conn, deps, user):
    proposal = propose(conn, deps, user=user)
    before = count(conn)
    view = service.approve(conn, at(1), user, proposal.proposal_id, deps)
    assert view["status"] == "refused" and view["code"] == "self_approval"
    assert new_events(conn, before) == [("approval_refused", "denied", user)]
    assert actions_taken(conn) == 0


@pytest.mark.parametrize("second", [MEERA, KIRAN])
def test_double_approval_executes_once(conn, deps, second):
    proposal = propose(conn, deps)
    first = service.approve(conn, at(1), MEERA, proposal.proposal_id, deps)
    again = service.approve(conn, at(2), second, proposal.proposal_id, deps)
    assert first["replayed"] is False and again["replayed"] is True
    assert again["action_id"] == first["action_id"] and actions_taken(conn) == 1
    assert service.default_idempotency_key(proposal.proposal_id) == f"ui_p{proposal.proposal_id}"


def test_an_expired_proposal_is_blocked(conn, deps):
    proposal = propose(conn, deps)
    view = service.approve(conn, at(hours=TTL + 1), MEERA, proposal.proposal_id, deps)
    assert view["status"] == "refused" and view["code"] == "expired"
    assert actions_taken(conn) == 0


def test_a_stale_stage_approval_is_blocked(conn, deps):
    proposal = propose(conn, deps)
    deps.lookup.set(COURIER_ORDER, OrderStage.DELIVERED)  # the order moved on
    before = count(conn)
    view = service.approve(conn, at(1), MEERA, proposal.proposal_id, deps)
    assert view["status"] == "refused" and view["code"] == "stage_changed"
    assert new_events(conn, before) == [("proposal_blocked", "denied", MEERA)]
    assert actions_taken(conn) == 0


def test_explicit_and_bad_idempotency_keys_and_unknown_proposal(conn, deps):
    proposal = propose(conn, deps)
    bad = service.approve(conn, at(1), MEERA, proposal.proposal_id, deps, "bad key!")
    assert bad["status"] == "refused" and bad["code"] == "invalid_input"
    good = service.approve(conn, at(1), MEERA, proposal.proposal_id, deps, "screen_key_1")
    assert good["status"] == "ok" and actions_taken(conn) == 1
    missing = service.approve(conn, at(1), MEERA, 999, deps)
    assert missing["status"] == "refused" and missing["code"] == "proposal_not_found"


def test_reject_works_and_is_logged(conn, deps):
    proposal = propose(conn, deps)
    before = count(conn)
    view = service.reject(conn, at(1), MEERA, proposal.proposal_id, "not needed")
    assert view == {"view": "reject", "status": "ok", "proposal_id": proposal.proposal_id,
                    "proposal_status": "rejected", "decision_code": "rejected"}  # fmt: skip
    assert new_events(conn, before) == [("proposal_rejected", "allowed", MEERA)]
    assert service.approval_queue(conn, at(1), MEERA)["rows"] == []


def test_the_proposer_withdraws_and_a_second_reject_is_refused(conn, deps):
    proposal = propose(conn, deps)
    assert service.reject(conn, at(1), RAVI, proposal.proposal_id)["decision_code"] == "withdrawn"
    again = service.reject(conn, at(1), MEERA, proposal.proposal_id)
    assert again["status"] == "refused" and again["code"] == "rejected"


def test_analyst_is_denied_reject_and_it_is_logged(conn, deps):
    proposal = propose(conn, deps)
    before = count(conn)
    view = service.reject(conn, at(1), ANALYST, proposal.proposal_id)
    assert view["status"] == "denied" and view["reason"] == "role_not_allowed"
    assert new_events(conn, before) == [("permission_check", "denied", ANALYST)]


# ---------------------------------------------------------------- (c) audit view


def test_audit_view_shape_newest_first_and_chain_ok(conn, deps):
    propose(conn, deps)
    view = service.audit_view(conn, at(0), RAVI, limit=3)
    assert view["status"] == "ok" and len(view["rows"]) == 3
    assert all(set(row) == set(service.AUDIT_FIELDS) for row in view["rows"])
    seqs = [row["seq"] for row in view["rows"]]
    head = audit.get_chain_head(conn)[0]
    assert seqs == [head, head - 1, head - 2]
    assert view["chain"]["ok"] is True and view["chain"]["first_bad_seq"] is None
    assert set(view["chain"]) == set(service.CHAIN_FIELDS)


def test_audit_view_never_shows_stored_inputs_or_results(conn, deps):
    propose(conn, deps)
    text = repr(service.audit_view(conn, at(0), KIRAN))
    assert "inputs_json" not in text and "result_json" not in text and "params" not in text


def test_analyst_is_denied_the_audit_view_and_it_is_logged(conn):
    before = count(conn)
    view = service.audit_view(conn, at(0), ANALYST)
    assert view["status"] == "denied" and view["reason"] == "role_not_allowed"
    entries = audit.list_entries(conn, after_seq=before, limit=10)
    assert [(e["event_type"], e["outcome"], e["subject"]) for e in entries] == [
        ("permission_check", "denied", "view_audit:audit_log")]  # fmt: skip


@pytest.mark.parametrize("limit", [0, config.TOOL_MAX_ROWS + 1, True, "5", 2.5])
def test_audit_view_refuses_a_bad_limit(conn, limit):
    view = service.audit_view(conn, at(0), RAVI, limit=limit)
    assert view["status"] == "error" and view["reason_code"] == "invalid_arguments"


def test_audit_view_row_cap(conn, deps):
    for _ in range(config.TOOL_MAX_ROWS + 5):
        service.risk_table(conn, at(0), ANALYST, deps)  # one log entry each
    view = service.audit_view(conn, at(0), RAVI, limit=config.TOOL_MAX_ROWS)
    assert len(view["rows"]) == config.TOOL_MAX_ROWS
    assert len(service.audit_view(conn, at(0), RAVI)["rows"]) == service.DEFAULT_AUDIT_ROWS


def test_audit_view_reports_a_broken_chain_on_a_tampered_scratch_copy(conn, deps, tmp_path):
    propose(conn, deps)
    copy_path = tmp_path / "tampered_copy.sqlite"
    target = sqlite3.connect(str(copy_path))
    conn.backup(target)
    target.close()
    copy = open_app_db(copy_path)
    try:
        for name in audit.TRIGGER_NAMES:
            copy.execute(f"DROP TRIGGER {name}")
        copy.execute("UPDATE audit_log SET subject = 'changed' WHERE seq = 3")
        view = service.audit_view(copy, at(0), RAVI)
        assert view["status"] == "ok" and view["chain"]["ok"] is False
        assert view["chain"]["first_bad_seq"] == 3
    finally:
        copy.close()
    assert service.audit_view(conn, at(0), RAVI)["chain"]["ok"] is True  # the original is intact


# ---------------------------------------------------------------- (d) chat


def session_with(conn, deps, script, budget=None):
    llm = FakeLLM(script)
    return service.new_chat_session(conn, at(0), llm, deps, session_call_budget=budget), llm


def test_chat_turn_returns_answer_tools_used_and_their_status(conn, deps):
    script = [tools_turn(tool_call("list_inflight_orders", {"limit": 5})),
              text_turn("The in-flight orders are listed by the tool.")]  # fmt: skip
    session, llm = session_with(conn, deps, script)
    before = count(conn)
    view = service.chat_turn(session, ANALYST, "Which orders are in flight?")
    assert view["status"] == "ok" and view["text"].startswith("The in-flight orders are listed")
    assert view["tools_used"] == ["list_inflight_orders"] and view["model_calls"] == 2
    assert len(llm.calls) == 2  # the FakeLLM was asked twice: tool call, then the answer
    assert view["tool_calls"] == [{"tool": "list_inflight_orders", "status": "ok",
                                   "reason_code": None}]  # fmt: skip
    assert [e[0] for e in new_events(conn, before)] == ["tool_call", "assistant_turn"]


def test_chat_records_a_refused_tool_and_resets_per_turn(conn, deps):
    propose_call = tool_call("propose_action", {"action_name": "warn_customer",
                                                "order_id": COURIER_ORDER,
                                                "reason": "late risk"})  # fmt: skip
    script = [tools_turn(propose_call), text_turn("I cannot propose that."),
              text_turn("No tools were needed.")]  # fmt: skip
    session, _ = session_with(conn, deps, script)
    first = service.chat_turn(session, ANALYST, "Warn the customer of the risky order.")
    assert first["tool_calls"] == [{"tool": "propose_action", "status": "refused",
                                    "reason_code": "permission_denied"}]  # fmt: skip
    second = service.chat_turn(session, ANALYST, "Anything else?")
    assert second["tool_calls"] == [] and second["tools_used"] == []


def test_chat_session_budget_holds_across_turns(conn, deps):
    session, _ = session_with(conn, deps, [text_turn("One."), text_turn("Two.")], budget=2)
    assert service.chat_turn(session, RAVI, "First?")["status"] == "ok"
    assert service.chat_turn(session, RAVI, "Second?")["status"] == "ok"
    assert service.chat_turn(session, RAVI, "Third?")["status"] == "budget_exhausted"


def test_chat_unknown_user_is_denied_without_a_model_call(conn, deps):
    session, llm = session_with(conn, deps, [text_turn("never sent")])
    before = count(conn)
    view = service.chat_turn(session, NOBODY, "Hello?")
    assert view["status"] == "denied" and view["answer_status"] == "refused"
    assert llm.calls == [] and view["tool_calls"] == []
    assert new_events(conn, before) == [("permission_check", "denied", NOBODY)]


# ---------------------------------------------------------------- outputs and new files


def test_no_view_output_has_a_forbidden_key_part(conn, deps):
    proposal = propose(conn, deps, action=ActionName.flag_order_for_review, order=PLACED_ORDER)
    script = [tools_turn(tool_call("top_risky_orders", {"n": 5})),
              text_turn("The ranking is in the tool result.")]  # fmt: skip
    session, _ = session_with(conn, deps, script)
    outputs = [
        service.risk_table(conn, at(0), ANALYST, deps),
        service.risk_table(conn, at(0), ANALYST, deps, stage="PLACED"),
        service.approval_queue(conn, at(0), ANALYST),
        service.approve(conn, at(1), MEERA, proposal.proposal_id, deps),
        service.approve(conn, at(1), ANALYST, proposal.proposal_id, deps),
        service.reject(conn, at(1), MEERA, proposal.proposal_id),
        service.audit_view(conn, at(1), KIRAN, limit=config.TOOL_MAX_ROWS),
        service.chat_turn(session, RAVI, "Which orders are most at risk?"),
    ]
    keys = {key.lower() for output in outputs for key in keys_in(output)}
    assert keys and [(k, part) for k in keys for part in FORBIDDEN_KEY_PARTS if part in k] == []


def test_the_service_creates_no_model_client_and_uses_no_screen_or_network_library():
    text = SERVICE_FILE.read_text(encoding="utf-8")
    for word in ("opsbrain.llm", "llm_client", "Compatible" + "LLM", "stream" + "lit",
                 "pan" + "das", "requests", "socket", "os.environ", "get" + "env"):  # fmt: skip
        assert word not in text, word


def test_the_new_files_exist_and_are_not_git_ignored():
    for path in NEW_FILES:
        assert path.is_file(), f"Missing file: {path}"
        assert not is_ignored(path.relative_to(ROOT).as_posix()), path.name


@pytest.mark.parametrize("path", NEW_FILES, ids=lambda p: p.name)
def test_the_new_files_have_no_forbidden_word_or_real_clock(path):
    text = path.read_text(encoding="utf-8")
    low = text.lower()
    assert [word for word in FORBIDDEN_WORDS if word in low] == [], path.name
    if path == SERVICE_FILE:
        assert [word for word in SRC_ONLY_WORDS if word in low] == [], path.name
    stopwatch_ok = path.name == "time_risk_table.py"  # the one owner-approved stopwatch file
    assert find_clock_offenders(text, stopwatch_ok) == [], path.name
