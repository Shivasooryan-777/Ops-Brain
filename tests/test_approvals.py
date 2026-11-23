"""Approvals: expiry, a different approver, idempotency, stage re-check, no-change, atomicity,
reject, dry run (same answer as the real thing), rollback, and negative controls."""

import json
import sqlite3
from decimal import Decimal

import pytest
from support_workflow import (
    ALLOWED_STAGE,
    FakeLookup,
    at,
    dump_workflow,
    entries_since,
    entry_count,
    new_db,
    params_for,
)

from opsbrain.ontology.actions import ActionName
from opsbrain.ontology.stages import OrderStage
from opsbrain.store import approvals, audit
from opsbrain.store.approvals import (
    approve_proposal,
    dry_run_approval,
    list_actions_taken,
    read_overlay,
    rollback_action,
)
from opsbrain.store.permissions import PermissionDeniedError
from opsbrain.store.policy import ApprovalPolicy, load_policy
from opsbrain.store.proposals import (
    expire_due_proposals,
    get_proposal,
    propose_action,
    reject_proposal,
)
from opsbrain.store.workflow_errors import (
    ActionRefusedError,
    CompensationCapError,
    IdempotencyKeyReuseError,
    NoChangeError,
    ProposalExpiredError,
    ProposalNotPendingError,
    RollbackConflictError,
    RollbackNotAllowedError,
    SelfApprovalError,
    StaleProposalError,
    WorkflowError,
)

POLICY = load_policy()
RAVI, MEERA, KIRAN, ASHA = "manager_ravi", "manager_meera", "admin_kiran", "analyst_asha"
FLAG, NUDGE = ActionName.flag_order_for_review, ActionName.nudge_seller
WARN, OFFER = ActionName.warn_customer, ActionName.offer_compensation


@pytest.fixture
def conn(tmp_path):
    connection = new_db(tmp_path / "app.sqlite")
    yield connection
    connection.close()


@pytest.fixture
def lookup():
    return FakeLookup()


def propose(conn, lookup, action, by=RAVI, clock=None, order_id=None, amount="10.00"):
    """Propose `action` on an order that is at the action's allowed stage."""
    order_id = order_id or f"order_{action.value}"
    if order_id not in lookup.orders:
        lookup.set(order_id, ALLOWED_STAGE[action])
    params = params_for(action, order_id, amount=amount)
    return propose_action(conn, clock or at(0), by, action, params, lookup, POLICY)


def actions_count(conn):
    return conn.execute("SELECT COUNT(*) FROM actions_taken").fetchone()[0]


def status_of(conn, proposal_id):
    return get_proposal(conn, at(0), RAVI, proposal_id).status


def try_approve(conn, clock, user, proposal_id, lookup, policy=POLICY, key="key_1"):
    """(result, None) on success, (None, error code) on a workflow refusal."""
    try:
        return approve_proposal(conn, clock, user, proposal_id, key, lookup, policy), None
    except WorkflowError as error:
        return None, error.code


# ---------------------------------------------------------------- 10 expiry


def test_expiry_boundary(conn, lookup):
    just_before = propose(conn, lookup, FLAG)
    result, code = try_approve(conn, at(23, 3599), MEERA, just_before.proposal_id, lookup)
    assert code is None and result.action_id == 1

    on_time = propose(conn, lookup, WARN)
    before = entry_count(conn)
    with pytest.raises(ProposalExpiredError) as refused:
        approve_proposal(conn, at(24), MEERA, on_time.proposal_id, "key_2", lookup, POLICY)
    assert refused.value.code == "expired"
    assert isinstance(refused.value, ProposalNotPendingError)
    assert status_of(conn, on_time.proposal_id) == "expired"
    new = entries_since(conn, before)
    expired = [e for e in new if e["event_type"] == "proposal_expired"]
    assert len(expired) == 1 and expired[0]["actor_user_id"] == "system"
    assert expired[0]["actor_role"] == "system" and expired[0]["outcome"] == "info"
    assert [e["event_type"] for e in new][-1] == "approval_refused"
    assert actions_count(conn) == 1
    assert audit.verify_chain(conn).ok


def test_sweep_expires_several_at_once(conn, lookup):
    ids = [propose(conn, lookup, action).proposal_id for action in ActionName]
    assert expire_due_proposals(conn, at(23, 3599)) == []
    before = entry_count(conn)
    assert expire_due_proposals(conn, at(POLICY.proposal_ttl_hours)) == ids
    assert [e["event_type"] for e in entries_since(conn, before)] == ["proposal_expired"] * len(ids)
    assert {status_of(conn, i) for i in ids} == {"expired"}
    assert expire_due_proposals(conn, at(100)) == []  # nothing left to expire
    assert audit.verify_chain(conn).ok


def test_custom_ttl_is_respected(conn, lookup):
    short = ApprovalPolicy(**dict(POLICY.model_dump(mode="json"), proposal_ttl_hours=2))
    lookup.set("o1", OrderStage.PLACED)
    p = propose_action(conn, at(0), RAVI, FLAG, params_for(FLAG, "o1"), lookup, short)
    assert expire_due_proposals(conn, at(1, 3599)) == []
    assert expire_due_proposals(conn, at(2)) == [p.proposal_id]


# ---------------------------------------------------------------- 11 happy path


@pytest.mark.parametrize("action, field, before, after", [
    (FLAG, "review_flagged", 0, 1),
    (NUDGE, "seller_nudge_count", 0, 1),
    (WARN, "customer_warned", 0, 1),
    (OFFER, "compensation_offered_brl", None, "10.00"),
])  # fmt: skip
def test_happy_path_for_each_action(conn, lookup, action, field, before, after):
    p = propose(conn, lookup, action)
    count = entry_count(conn)
    result = approve_proposal(conn, at(1), MEERA, p.proposal_id, "key_ok", lookup, POLICY)
    assert result.replayed is False
    assert result.diff == [{"field": field, "before": before, "after": after}]
    done = get_proposal(conn, at(1), RAVI, p.proposal_id)
    assert (done.status, done.decided_by) == ("executed", MEERA)
    rows = list_actions_taken(conn, at(1), ASHA)
    assert len(rows) == 1
    row = rows[0]
    assert (row.proposal_id, row.idempotency_key, row.approved_by, row.status) == (
        p.proposal_id, "key_ok", MEERA, "executed")  # fmt: skip
    assert json.loads(row.diff_json) == result.diff
    assert read_overlay(conn, p.order_id)[field] == after
    new = entries_since(conn, count)
    assert [e["event_type"] for e in new] == ["action_executed"]
    assert new[0]["actor_user_id"] == MEERA and new[0]["outcome"] == "allowed"
    assert audit.verify_chain(conn).ok


# ---------------------------------------------------------------- 12 and 13 who may approve


@pytest.mark.parametrize("proposer, other", [(RAVI, MEERA), (KIRAN, RAVI)])
def test_self_approval_is_refused_for_every_role(conn, lookup, proposer, other):
    p = propose(conn, lookup, FLAG, by=proposer)
    before_rows, before_entries = dump_workflow(conn), entry_count(conn)
    with pytest.raises(SelfApprovalError) as refused:
        approve_proposal(conn, at(1), proposer, p.proposal_id, "self_key", lookup, POLICY)
    assert refused.value.code == "self_approval"
    assert dump_workflow(conn) == before_rows
    new = entries_since(conn, before_entries)
    assert [(e["event_type"], e["outcome"]) for e in new] == [("approval_refused", "denied")]
    assert json.loads(new[0]["result_json"])["code"] == "self_approval"
    # a different authorised person can approve it
    assert approve_proposal(conn, at(1), other, p.proposal_id, "k2", lookup, POLICY).action_id
    assert audit.verify_chain(conn).ok


def test_admin_can_approve_a_managers_proposal(conn, lookup):
    p = propose(conn, lookup, NUDGE, by=RAVI)
    assert (
        approve_proposal(conn, at(1), KIRAN, p.proposal_id, "k", lookup, POLICY).replayed is False
    )


def test_analyst_cannot_approve_or_dry_run(conn, lookup):
    p = propose(conn, lookup, FLAG)
    for call in (
        lambda: approve_proposal(conn, at(1), ASHA, p.proposal_id, "k", lookup, POLICY),
        lambda: dry_run_approval(conn, at(1), ASHA, p.proposal_id, lookup, POLICY),
    ):
        before = entry_count(conn)
        with pytest.raises(PermissionDeniedError):
            call()
        new = entries_since(conn, before)
        assert [(e["event_type"], e["outcome"]) for e in new] == [("permission_check", "denied")]
    assert status_of(conn, p.proposal_id) == "pending"


# ---------------------------------------------------------------- 14 idempotency


def test_idempotency(conn, lookup):
    p = propose(conn, lookup, NUDGE)
    first = approve_proposal(conn, at(1), MEERA, p.proposal_id, "same_key", lookup, POLICY)
    overlay = read_overlay(conn, p.order_id)
    before_actions, before_entries = actions_count(conn), entry_count(conn)

    again = approve_proposal(conn, at(2), MEERA, p.proposal_id, "same_key", lookup, POLICY)
    assert again.replayed is True
    assert (again.action_id, again.diff) == (first.action_id, first.diff)
    assert actions_count(conn) == before_actions
    assert read_overlay(conn, p.order_id) == overlay
    new = entries_since(conn, before_entries)
    assert [(e["event_type"], e["outcome"]) for e in new] == [("approval_replayed", "info")]

    with pytest.raises(ProposalNotPendingError) as refused:
        approve_proposal(conn, at(2), MEERA, p.proposal_id, "other_key", lookup, POLICY)
    assert refused.value.code == "executed"

    second = propose(conn, lookup, FLAG)
    with pytest.raises(IdempotencyKeyReuseError):
        approve_proposal(conn, at(2), MEERA, second.proposal_id, "same_key", lookup, POLICY)
    assert status_of(conn, second.proposal_id) == "pending"
    assert actions_count(conn) == before_actions
    assert audit.verify_chain(conn).ok


@pytest.mark.parametrize("bad_key", ["", "k" * 65, "has space", "semi;colon", None, 12])
def test_bad_idempotency_key_is_refused_without_blocking(conn, lookup, bad_key):
    p = propose(conn, lookup, FLAG)
    with pytest.raises(ActionRefusedError) as refused:
        approve_proposal(conn, at(1), MEERA, p.proposal_id, bad_key, lookup, POLICY)
    assert refused.value.code == "invalid_input"
    assert status_of(conn, p.proposal_id) == "pending"


def test_unique_columns_are_enforced_by_the_database(conn, lookup):
    p = propose(conn, lookup, FLAG)
    approve_proposal(conn, at(1), MEERA, p.proposal_id, "db_key", lookup, POLICY)
    sql = ("INSERT INTO actions_taken (action_id, proposal_id, idempotency_key, action_name, "
           "order_id, approved_by, executed_at, diff_json, status) "
           "VALUES (?, ?, ?, 'x', 'o', 'u', 't', '[]', 'executed')")  # fmt: skip
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(sql, (99, p.proposal_id, "fresh_key"))  # same proposal
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(sql, (99, 12345, "db_key"))  # same key
    assert actions_count(conn) == 1


# ---------------------------------------------------------------- 15 stale, and a tighter cap


STALE_CASES = [(a, s) for a in ActionName for s in OrderStage if s != ALLOWED_STAGE[a]]


@pytest.mark.parametrize("action, stage_now", STALE_CASES)
def test_stale_proposal_is_blocked(conn, lookup, action, stage_now):
    p = propose(conn, lookup, action)
    lookup.set(p.order_id, stage_now)
    before = entry_count(conn)
    with pytest.raises(StaleProposalError) as refused:
        approve_proposal(conn, at(1), MEERA, p.proposal_id, "k", lookup, POLICY)
    assert refused.value.code == "stage_changed"
    assert (refused.value.stage_then, refused.value.stage_now) == (
        ALLOWED_STAGE[action].value, stage_now.value)  # fmt: skip
    done = get_proposal(conn, at(1), RAVI, p.proposal_id)
    assert (done.status, done.decision_code) == ("blocked", "stage_changed")
    assert actions_count(conn) == 0
    assert read_overlay(conn, p.order_id) == read_overlay(conn, "never_touched")
    new = entries_since(conn, before)
    assert [(e["event_type"], e["outcome"]) for e in new] == [("proposal_blocked", "denied")]
    logged = json.loads(new[0]["result_json"])
    assert (logged["stage_then"], logged["stage_now"]) == (ALLOWED_STAGE[action].value,
                                                           stage_now.value)  # fmt: skip
    assert audit.verify_chain(conn).ok


def test_tighter_policy_at_approval_blocks_on_the_cap(conn, lookup):
    p = propose(conn, lookup, OFFER, amount="10.00")
    tight = ApprovalPolicy(**dict(POLICY.model_dump(mode="json"), compensation_cap_brl="5.00"))
    with pytest.raises(CompensationCapError) as refused:
        approve_proposal(conn, at(1), MEERA, p.proposal_id, "k", lookup, tight)
    assert refused.value.code == "compensation_cap_exceeded"
    done = get_proposal(conn, at(1), RAVI, p.proposal_id)
    assert (done.status, done.decision_code) == ("blocked", "compensation_cap_exceeded")
    assert actions_count(conn) == 0


# ---------------------------------------------------------------- 16 no change, 17 atomic


def test_flagging_twice_is_blocked_with_no_change(conn, lookup):
    first = propose(conn, lookup, FLAG)
    approve_proposal(conn, at(1), MEERA, first.proposal_id, "k1", lookup, POLICY)
    second = propose(conn, lookup, FLAG, clock=at(2))
    with pytest.raises(NoChangeError) as refused:
        approve_proposal(conn, at(3), MEERA, second.proposal_id, "k2", lookup, POLICY)
    assert refused.value.code == "no_change"
    done = get_proposal(conn, at(3), RAVI, second.proposal_id)
    assert (done.status, done.decision_code) == ("blocked", "no_change")
    assert actions_count(conn) == 1


def test_approval_is_atomic_when_the_audit_insert_fails(conn, lookup, monkeypatch):
    p = propose(conn, lookup, WARN)
    before_rows, before_head = dump_workflow(conn), audit.get_chain_head(conn)

    def broken(*args, **kwargs):
        raise RuntimeError("audit store is broken")

    monkeypatch.setattr(audit, "append_entry_in_transaction", broken)
    with pytest.raises(RuntimeError):
        approve_proposal(conn, at(1), MEERA, p.proposal_id, "k", lookup, POLICY)
    monkeypatch.undo()
    assert not conn.in_transaction
    assert dump_workflow(conn) == before_rows  # still pending, no action row, overlay unchanged
    assert audit.get_chain_head(conn) == before_head
    assert audit.verify_chain(conn).ok


# ---------------------------------------------------------------- 18 reject


def test_reject_rules(conn, lookup):
    by_other = propose(conn, lookup, FLAG)
    rejected = reject_proposal(conn, at(1), MEERA, by_other.proposal_id, "not needed")
    assert (rejected.status, rejected.decision_code, rejected.decided_by) == (
        "rejected", "rejected", MEERA)  # fmt: skip
    with pytest.raises(ProposalNotPendingError) as refused:
        approve_proposal(conn, at(1), KIRAN, by_other.proposal_id, "k", lookup, POLICY)
    assert refused.value.code == "rejected"

    own = propose(conn, lookup, NUDGE)
    withdrawn = reject_proposal(conn, at(1), RAVI, own.proposal_id, "my mistake")
    assert (withdrawn.status, withdrawn.decision_code) == ("rejected", "withdrawn")

    third = propose(conn, lookup, WARN)
    with pytest.raises(PermissionDeniedError):
        reject_proposal(conn, at(1), ASHA, third.proposal_id, "no")
    assert status_of(conn, third.proposal_id) == "pending"
    with pytest.raises(ProposalNotPendingError):
        reject_proposal(conn, at(1), MEERA, by_other.proposal_id, "again")
    entries = [e["event_type"] for e in audit.list_entries(conn, limit=1000)]
    assert entries.count("proposal_rejected") == 2
    assert audit.verify_chain(conn).ok


# ---------------------------------------------------------------- 19 dry run equals the real thing


def _setup_scenario(conn, lookup, name):
    """Build one scenario. Returns (approver, clock, proposal_id)."""
    kind, _, detail = name.partition(":")
    if kind == "happy":
        p = propose(conn, lookup, ActionName(detail))
        return MEERA, at(1), p.proposal_id
    if kind == "self":
        p = propose(conn, lookup, FLAG, by=detail)
        return detail, at(1), p.proposal_id
    if kind == "stale":
        action, stage = detail.split("@")
        p = propose(conn, lookup, ActionName(action))
        lookup.set(p.order_id, OrderStage(stage))
        return MEERA, at(1), p.proposal_id
    # no_change: flag an order that was already flagged by an earlier executed approval
    first = propose(conn, lookup, FLAG)
    approve_proposal(conn, at(1), MEERA, first.proposal_id, "earlier", lookup, POLICY)
    p = propose(conn, lookup, FLAG, clock=at(2))
    return MEERA, at(3), p.proposal_id


SCENARIOS = (
    [f"happy:{a.value}" for a in ActionName]
    + [f"self:{RAVI}", f"self:{KIRAN}"]
    + [f"stale:{a.value}@{s.value}" for a, s in STALE_CASES]
    + ["no_change"]
)


@pytest.mark.parametrize("name", SCENARIOS)
def test_dry_run_changes_nothing_and_agrees_with_the_real_approval(conn, lookup, name):
    approver, clock, proposal_id = _setup_scenario(conn, lookup, name)
    before_rows, before_entries = dump_workflow(conn), entry_count(conn)
    dry = dry_run_approval(conn, clock, approver, proposal_id, lookup, POLICY)
    assert dump_workflow(conn) == before_rows
    new = entries_since(conn, before_entries)
    assert [(e["event_type"], e["outcome"]) for e in new] == [("approval_dry_run", "info")]

    result, code = try_approve(conn, clock, approver, proposal_id, lookup, key="real_key")
    assert dry.would_succeed == (code is None)
    assert dry.blocking_codes == ([] if code is None else [code])
    assert dry.diff == (result.diff if result is not None else [])
    assert audit.verify_chain(conn).ok


# ---------------------------------------------------------------- 20 rollback


def test_rollback_restores_and_is_recorded(conn, lookup):
    p = propose(conn, lookup, OFFER, amount="12.50")
    done = approve_proposal(conn, at(1), MEERA, p.proposal_id, "k", lookup, POLICY)
    before_overlay = {d["field"]: d["before"] for d in done.diff}
    count = entry_count(conn)
    lookup.set(p.order_id, OrderStage.DELIVERED)  # no stage check on rollback
    back = rollback_action(conn, at(2), KIRAN, done.action_id, "customer refused the offer")
    assert (back.status, back.rolled_back_by, back.rolled_back_at) == (
        "rolled_back", KIRAN, at(2).now().isoformat(timespec="seconds"))  # fmt: skip
    overlay = read_overlay(conn, p.order_id)
    assert {field: overlay[field] for field in before_overlay} == before_overlay
    new = entries_since(conn, count)
    assert [(e["event_type"], e["outcome"]) for e in new] == [("action_rolled_back", "allowed")]
    assert status_of(conn, p.proposal_id) == "executed"

    count = entry_count(conn)
    with pytest.raises(RollbackNotAllowedError) as refused:
        rollback_action(conn, at(3), KIRAN, done.action_id, "again")
    assert refused.value.code == "already_rolled_back"
    assert [e["event_type"] for e in entries_since(conn, count)] == ["rollback_refused"]

    with pytest.raises(PermissionDeniedError):
        rollback_action(conn, at(3), ASHA, done.action_id, "analyst")
    with pytest.raises(RollbackNotAllowedError) as refused:
        rollback_action(conn, at(3), KIRAN, 999, "missing")
    assert refused.value.code == "action_not_found"
    assert audit.verify_chain(conn).ok


def test_rollback_after_a_later_change_is_a_conflict(conn, lookup):
    first = propose(conn, lookup, NUDGE)
    a1 = approve_proposal(conn, at(1), MEERA, first.proposal_id, "k1", lookup, POLICY)
    second = propose(conn, lookup, NUDGE, clock=at(2))
    approve_proposal(conn, at(3), MEERA, second.proposal_id, "k2", lookup, POLICY)
    before = dump_workflow(conn)
    with pytest.raises(RollbackConflictError) as refused:
        rollback_action(conn, at(4), KIRAN, a1.action_id, "undo the first nudge")
    assert refused.value.code == "overlay_changed"
    assert dump_workflow(conn) == before


def test_new_proposal_after_rollback_works_end_to_end(conn, lookup):
    first = propose(conn, lookup, FLAG)
    a1 = approve_proposal(conn, at(1), MEERA, first.proposal_id, "k1", lookup, POLICY)
    rollback_action(conn, at(2), KIRAN, a1.action_id, "flagged by mistake")
    assert read_overlay(conn, first.order_id)["review_flagged"] == 0
    second = propose(conn, lookup, FLAG, clock=at(3))
    a2 = approve_proposal(conn, at(4), MEERA, second.proposal_id, "k2", lookup, POLICY)
    assert a2.diff == a1.diff
    assert read_overlay(conn, first.order_id)["review_flagged"] == 1
    assert audit.verify_chain(conn).ok


# ---------------------------------------------------------------- 21 negative controls


def test_without_the_self_check_self_approval_would_execute(conn, lookup, monkeypatch):
    p = propose(conn, lookup, FLAG, by=RAVI)
    monkeypatch.setattr(approvals, "_check_not_self_approval", lambda *args, **kwargs: None)
    result = approve_proposal(conn, at(1), RAVI, p.proposal_id, "k", lookup, POLICY)
    assert result.action_id and status_of(conn, p.proposal_id) == "executed"


def test_without_the_stage_check_a_stale_approval_would_execute(conn, lookup, monkeypatch):
    p = propose(conn, lookup, WARN)
    lookup.set(p.order_id, OrderStage.DELIVERED)
    monkeypatch.setattr(approvals, "_check_stage_still_allowed", lambda *args, **kwargs: None)
    result = approve_proposal(conn, at(1), MEERA, p.proposal_id, "k", lookup, POLICY)
    assert result.action_id and status_of(conn, p.proposal_id) == "executed"


def test_the_fake_lookup_is_really_asked_again_at_approval(conn, lookup):
    p = propose(conn, lookup, FLAG)
    calls = lookup.calls
    approve_proposal(conn, at(1), MEERA, p.proposal_id, "k", lookup, POLICY)
    assert lookup.calls == calls + 1
    assert Decimal(0) < FakeLookup.DEFAULT_VALUE
