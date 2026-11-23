"""Self-approval is refused UNCONDITIONALLY: no flag or constant can switch the check off."""

import pytest
from support_workflow import FakeLookup, at, new_db, params_for

from opsbrain.ontology import actions
from opsbrain.ontology.actions import ActionName
from opsbrain.ontology.stages import OrderStage
from opsbrain.store import approvals, proposals
from opsbrain.store.approvals import approve_proposal
from opsbrain.store.policy import load_policy
from opsbrain.store.proposals import propose_action
from opsbrain.store.workflow_errors import SelfApprovalError

POLICY = load_policy()


def flag_like_names(module):
    """Every module-level True/False whose name mentions self-approval."""
    return [name for name, value in vars(module).items()
            if isinstance(value, bool) and "self" in name.lower() and "approv" in name.lower()]  # fmt: skip


def test_the_registry_flag_exists_and_is_found():
    assert "cannot_self_approve" in flag_like_names(actions)


@pytest.mark.parametrize("proposer", ["manager_ravi", "admin_kiran"])
def test_self_approval_is_refused_with_every_flag_switched_off(tmp_path, monkeypatch, proposer):
    for module in (actions, approvals, proposals):
        for name in flag_like_names(module):
            monkeypatch.setattr(module, name, False)
    assert actions.cannot_self_approve is False
    conn = new_db(tmp_path / "app.sqlite")
    lookup = FakeLookup()
    lookup.set("o1", OrderStage.PLACED)
    action = ActionName.flag_order_for_review
    try:
        p = propose_action(conn, at(0), proposer, action, params_for(action, "o1"), lookup, POLICY)
        with pytest.raises(SelfApprovalError):
            approve_proposal(conn, at(1), proposer, p.proposal_id, "k", lookup, POLICY)
        status = conn.execute("SELECT status FROM proposals").fetchone()[0]
        assert status == "pending"
    finally:
        conn.close()
