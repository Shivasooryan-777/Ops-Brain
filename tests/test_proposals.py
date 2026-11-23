"""Proposals: who may propose what, at which stage, and every refusal is logged and kept."""

import json
from datetime import datetime, timedelta
from decimal import Decimal

import pytest
from support_workflow import (
    ALLOWED_STAGE,
    FakeLookup,
    at,
    entries_since,
    entry_count,
    new_db,
    params_for,
)

from opsbrain.ontology.actions import ActionName
from opsbrain.ontology.stages import OrderStage
from opsbrain.store import audit
from opsbrain.store.approvals import approve_proposal
from opsbrain.store.permissions import PermissionDeniedError
from opsbrain.store.policy import compensation_cap, load_policy
from opsbrain.store.proposals import (
    expire_due_proposals,
    get_proposal,
    list_proposals,
    propose_action,
    reject_proposal,
)
from opsbrain.store.workflow_errors import (
    ActionRefusedError,
    CompensationCapError,
    DuplicatePendingProposalError,
    OrderNotFoundError,
    WorkflowError,
)

POLICY = load_policy()
MANAGER = "manager_ravi"
OTHER_MANAGER = "manager_meera"


@pytest.fixture
def conn(tmp_path):
    connection = new_db(tmp_path / "app.sqlite")
    yield connection
    connection.close()


@pytest.fixture
def lookup():
    fake = FakeLookup()
    for stage in OrderStage:
        fake.set(f"order_{stage.value.lower()}", stage)
    fake.set("order_no_items", OrderStage.WITH_COURIER, value=None)
    return fake


def order_at(stage):
    return f"order_{stage.value.lower()}"


def proposal_count(conn):
    return conn.execute("SELECT COUNT(*) FROM proposals").fetchone()[0]


# 6
@pytest.mark.parametrize("action", list(ActionName))
def test_each_action_at_its_stage_creates_a_pending_proposal(conn, lookup, action):
    clock = at(5)
    before = entry_count(conn)
    proposal = propose_action(conn, clock, MANAGER, action, params_for(action, order_at(
        ALLOWED_STAGE[action])), lookup, POLICY)  # fmt: skip
    assert proposal.status == "pending"
    assert proposal.action_name == action.value
    assert proposal.proposed_by == MANAGER and proposal.proposer_role == "ops_manager"
    assert datetime.fromisoformat(proposal.proposed_at) == clock.now()
    expected_expiry = clock.now() + timedelta(hours=POLICY.proposal_ttl_hours)
    assert datetime.fromisoformat(proposal.expires_at) == expected_expiry
    assert proposal.stage_at_proposal == ALLOWED_STAGE[action].value
    new = entries_since(conn, before)
    assert [e["event_type"] for e in new] == ["proposal_created"]
    assert new[0]["outcome"] == "allowed" and new[0]["actor_user_id"] == MANAGER
    assert audit.verify_chain(conn).ok


def test_compensation_amount_is_stored_with_two_decimals(conn, lookup):
    action = ActionName.offer_compensation
    p = propose_action(conn, at(0), MANAGER, action,
                       params_for(action, order_at(OrderStage.WITH_COURIER), amount="7.5"),
                       lookup, POLICY)  # fmt: skip
    assert json.loads(p.params_json)["amount_brl"] == "7.50"


def assert_refused(conn, call, code, error_type=WorkflowError, event="proposal_refused"):
    """The call raises `code`, writes exactly ONE entry that survives, and creates no proposal."""
    before_entries, before_rows = entry_count(conn), proposal_count(conn)
    with pytest.raises(error_type) as refused:
        call()
    assert getattr(refused.value, "code", getattr(refused.value, "reason", None)) == code
    assert not conn.in_transaction
    new = entries_since(conn, before_entries)
    assert len(new) == 1
    assert new[0]["event_type"] == event
    assert proposal_count(conn) == before_rows
    assert audit.verify_chain(conn).ok
    return new[0]


# 7
@pytest.mark.parametrize("action", list(ActionName))
@pytest.mark.parametrize("stage", list(OrderStage))
def test_actions_by_stage_follow_rule_6_5(conn, lookup, action, stage):
    params = params_for(action, order_at(stage))
    call = lambda: propose_action(conn, at(0), MANAGER, action, params, lookup, POLICY)
    if stage == ALLOWED_STAGE[action]:
        assert call().status == "pending"
    else:
        entry = assert_refused(conn, call, "stage_not_allowed", ActionRefusedError)
        assert entry["outcome"] == "denied"
        assert json.loads(entry["result_json"])["code"] == "stage_not_allowed"


# 8
PLACED_FLAG = ActionName.flag_order_for_review
COMP = ActionName.offer_compensation


def refusal_cases():
    placed, courier = order_at(OrderStage.PLACED), order_at(OrderStage.WITH_COURIER)
    # The fake order value comes from FakeLookup's default; the cap comes from the policy.
    one_cent_above_cap = compensation_cap(FakeLookup.DEFAULT_VALUE, POLICY) + Decimal("0.01")
    return [
        ("unknown_action", "delete_order", {"order_id": placed, "reason": "x"}, ActionRefusedError,
         "error"),
        ("order_not_found", PLACED_FLAG, {"order_id": "no_such_order", "reason": "x"},
         OrderNotFoundError, "error"),
        ("invalid_input", PLACED_FLAG, {"order_id": placed, "reason": "   "}, ActionRefusedError,
         "error"),
        ("invalid_input", PLACED_FLAG, {"order_id": placed, "reason": "r" * 501},
         ActionRefusedError, "error"),
        ("invalid_input", COMP, {"order_id": courier, "reason": "late"}, ActionRefusedError,
         "error"),
        ("invalid_input", COMP, {"order_id": courier, "reason": "late", "amount_brl": "0"},
         ActionRefusedError, "error"),
        ("invalid_input", COMP, {"order_id": courier, "reason": "late", "amount_brl": "1.005"},
         ActionRefusedError, "error"),
        ("invalid_input", PLACED_FLAG, {"order_id": placed, "reason": "x", "role": "admin"},
         ActionRefusedError, "error"),
        ("invalid_input", PLACED_FLAG, "not a dict", ActionRefusedError, "error"),
        ("compensation_cap_exceeded", COMP,
         {"order_id": courier, "reason": "late", "amount_brl": str(one_cent_above_cap)},
         CompensationCapError,
         "denied"),
        ("order_value_unknown", COMP,
         {"order_id": "order_no_items", "reason": "late", "amount_brl": "1.00"},
         CompensationCapError, "denied"),
    ]  # fmt: skip


@pytest.mark.parametrize("code, action, params, error_type, outcome", refusal_cases())
def test_other_refusals_are_logged_and_create_nothing(
    conn, lookup, code, action, params, error_type, outcome
):
    call = lambda: propose_action(conn, at(0), MANAGER, action, params, lookup, POLICY)
    entry = assert_refused(conn, call, code, error_type)
    assert entry["outcome"] == outcome
    assert entry["actor_user_id"] == MANAGER and entry["actor_role"] == "ops_manager"


def test_analyst_is_denied_by_authorize(conn, lookup):
    params = params_for(PLACED_FLAG, order_at(OrderStage.PLACED))
    call = lambda: propose_action(conn, at(0), "analyst_asha", PLACED_FLAG, params, lookup, POLICY)
    entry = assert_refused(conn, call, "role_not_allowed", PermissionDeniedError,
                           event="permission_check")  # fmt: skip
    assert entry["outcome"] == "denied" and entry["actor_user_id"] == "analyst_asha"


def test_duplicate_pending_is_refused(conn, lookup):
    params = params_for(PLACED_FLAG, order_at(OrderStage.PLACED))
    propose_action(conn, at(0), MANAGER, PLACED_FLAG, params, lookup, POLICY)
    call = lambda: propose_action(conn, at(1), OTHER_MANAGER, PLACED_FLAG, params, lookup, POLICY)
    entry = assert_refused(conn, call, "duplicate_pending", DuplicatePendingProposalError)
    assert entry["outcome"] == "denied"


def test_the_cap_comes_from_the_policy_value(conn, lookup):
    """The amount exactly at the cap is accepted (complements the cap + 0.01 refusal)."""
    courier = order_at(OrderStage.WITH_COURIER)
    cap = compensation_cap(lookup(courier, at(0)).order_value_brl, POLICY)
    params = {"order_id": courier, "reason": "late", "amount_brl": str(cap)}
    assert propose_action(conn, at(0), MANAGER, COMP, params, lookup, POLICY).status == "pending"


# 9
@pytest.mark.parametrize("how", ["rejected", "expired", "executed"])
def test_new_pending_allowed_after_the_first_is_closed(conn, lookup, how):
    params = params_for(PLACED_FLAG, order_at(OrderStage.PLACED))
    first = propose_action(conn, at(0), MANAGER, PLACED_FLAG, params, lookup, POLICY)
    later = at(1)
    if how == "rejected":
        reject_proposal(conn, later, OTHER_MANAGER, first.proposal_id, "not needed")
    elif how == "expired":
        later = at(POLICY.proposal_ttl_hours)
        assert expire_due_proposals(conn, later) == [first.proposal_id]
    else:
        approve_proposal(conn, later, OTHER_MANAGER, first.proposal_id, "key_1", lookup, POLICY)
    second = propose_action(conn, later, MANAGER, PLACED_FLAG, params, lookup, POLICY)
    assert second.status == "pending" and second.proposal_id != first.proposal_id
    assert get_proposal(conn, later, MANAGER, first.proposal_id).status == how
    assert audit.verify_chain(conn).ok


def test_list_and_get_need_read_data_and_ids_count_up(conn, lookup):
    for stage in (OrderStage.PLACED, OrderStage.WITH_COURIER):
        action = PLACED_FLAG if stage == OrderStage.PLACED else ActionName.warn_customer
        propose_action(conn, at(0), MANAGER, action, params_for(action, order_at(stage)), lookup,
                       POLICY)  # fmt: skip
    listed = list_proposals(conn, at(0), "analyst_asha")
    assert [p.proposal_id for p in listed] == [1, 2]
    assert list_proposals(conn, at(0), "analyst_asha", status="executed") == []
    with pytest.raises(PermissionDeniedError):
        list_proposals(conn, at(0), "nobody_here")
    with pytest.raises(PermissionDeniedError):
        get_proposal(conn, at(0), "nobody_here", 1)
