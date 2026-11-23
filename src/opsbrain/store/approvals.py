"""Approvals: a DIFFERENT authorised human approves a pending proposal (business rule 6.8).

- Nobody approves their own proposal (any role, including admin).
- The order's stage is re-checked at approval time with the CURRENT pretend clock.
- Approving twice with the same idempotency key performs the action once.
- A dry run shows the exact diff and uses the SAME checks as the real approval.
- An executed action can be rolled back (restoring our own overlay record).
Executing an action only records it (actions_taken and order_overlay); nothing external happens.
Refusals are logged inside the transaction, COMMITTED, and only then raised.
"""

import json
import re
import sqlite3

from pydantic import BaseModel, ConfigDict

from opsbrain.ontology.actions import ActionName, Role
from opsbrain.store import audit, permissions
from opsbrain.store.policy import check_compensation_amount
from opsbrain.store.proposals import (
    Proposal,
    begin_write,
    expire_due_proposals,
    is_due,
    load_proposal,
    log_refusal_and_commit,
    loggable,
    mark_expired_in_transaction,
    not_pending_error,
    rollback_if_open,
    stored_params,
    validate_request,
)
from opsbrain.store.workflow_errors import (
    ActionRefusedError,
    CompensationCapError,
    IdempotencyKeyReuseError,
    NoChangeError,
    OrderNotFoundError,
    ProposalExpiredError,
    ProposalNotFoundError,
    ProposalNotPendingError,
    RollbackConflictError,
    RollbackNotAllowedError,
    SelfApprovalError,
    StaleProposalError,
    WorkflowError,
)

# The overlay column each action changes.
OVERLAY_FIELD = {
    ActionName.flag_order_for_review: "review_flagged",
    ActionName.nudge_seller: "seller_nudge_count",
    ActionName.warn_customer: "customer_warned",
    ActionName.offer_compensation: "compensation_offered_brl",
}
OVERLAY_COLUMNS = ("review_flagged", "seller_nudge_count", "customer_warned",
                   "compensation_offered_brl")  # fmt: skip
# A missing overlay row means these values.
OVERLAY_DEFAULTS = {"review_flagged": 0, "seller_nudge_count": 0, "customer_warned": 0,
                    "compensation_offered_brl": None}  # fmt: skip
# One fixed UPDATE per column (no SQL is built from data).
OVERLAY_UPDATE_SQL = {
    "review_flagged": "UPDATE order_overlay SET review_flagged = ? WHERE order_id = ?",
    "seller_nudge_count": "UPDATE order_overlay SET seller_nudge_count = ? WHERE order_id = ?",
    "customer_warned": "UPDATE order_overlay SET customer_warned = ? WHERE order_id = ?",
    "compensation_offered_brl": (
        "UPDATE order_overlay SET compensation_offered_brl = ? WHERE order_id = ?"
    ),
}

# 1 to 64 letters, digits, underscores or hyphens.
IDEMPOTENCY_KEY_PATTERN = r"^[A-Za-z0-9_-]{1,64}$"

# Refusals at approval time that BLOCK the proposal for good (it can never be approved).
BLOCKING_ERRORS = (StaleProposalError, CompensationCapError, NoChangeError, OrderNotFoundError)

ACTION_COLUMNS = (
    "action_id", "proposal_id", "idempotency_key", "action_name", "order_id", "approved_by",
    "executed_at", "diff_json", "status", "rolled_back_by", "rolled_back_at",
)  # fmt: skip


class ActionTaken(BaseModel):
    """One row of the actions_taken table."""

    model_config = ConfigDict(frozen=True)

    action_id: int
    proposal_id: int
    idempotency_key: str
    action_name: str
    order_id: str
    approved_by: str
    executed_at: str
    diff_json: str
    status: str
    rolled_back_by: str | None
    rolled_back_at: str | None


class DryRunResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    would_succeed: bool
    blocking_codes: list[str]
    diff: list[dict]


class ApprovalResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    proposal_id: int
    action_id: int
    replayed: bool
    diff: list[dict]


# ---------------------------------------------------------------- reading rows


def load_action(conn, action_id) -> ActionTaken | None:
    row = conn.execute(
        f"SELECT {', '.join(ACTION_COLUMNS)} FROM actions_taken WHERE action_id = ?", (action_id,)
    ).fetchone()
    return None if row is None else ActionTaken(**dict(zip(ACTION_COLUMNS, row)))


def _action_with_key(conn, idempotency_key: str) -> ActionTaken | None:
    row = conn.execute(
        f"SELECT {', '.join(ACTION_COLUMNS)} FROM actions_taken WHERE idempotency_key = ?",
        (idempotency_key,),
    ).fetchone()
    return None if row is None else ActionTaken(**dict(zip(ACTION_COLUMNS, row)))


def read_overlay(conn, order_id: str) -> dict:
    """Our simulated record for the order (the defaults if there is no row yet)."""
    row = conn.execute(
        f"SELECT {', '.join(OVERLAY_COLUMNS)} FROM order_overlay WHERE order_id = ?", (order_id,)
    ).fetchone()
    return dict(OVERLAY_DEFAULTS) if row is None else dict(zip(OVERLAY_COLUMNS, row))


def list_actions_taken(conn, clock, user_id) -> list:
    """All actions taken, ordered by id. Needs read_data."""
    expire_due_proposals(conn, clock)
    permissions.authorize(conn, clock, user_id, "read_data", "actions_taken", {})
    rows = conn.execute(
        f"SELECT {', '.join(ACTION_COLUMNS)} FROM actions_taken ORDER BY action_id"
    ).fetchall()
    return [ActionTaken(**dict(zip(ACTION_COLUMNS, row))) for row in rows]


# ---------------------------------------------------------------- the diff


def compute_diff(proposal: Proposal, overlay: dict) -> list:
    """What the action would change: [{"field", "before", "after"}], sorted by field.

    A field whose value would stay the same is left out, so an empty list means "no change".
    """
    action = ActionName(proposal.action_name)
    field = OVERLAY_FIELD[action]
    before = overlay[field]
    if action == ActionName.nudge_seller:
        after = before + 1
    elif action == ActionName.offer_compensation:
        after = stored_params(proposal)["amount_brl"]
    else:  # flag_order_for_review, warn_customer
        after = 1
    items = [] if before == after else [{"field": field, "before": before, "after": after}]
    return sorted(items, key=lambda item: item["field"])


def _apply_overlay(conn, order_id: str, diff: list, which: str) -> None:
    """Write the "after" (approve) or "before" (rollback) values into the overlay."""
    conn.execute(
        "INSERT INTO order_overlay (order_id) VALUES (?) ON CONFLICT (order_id) DO NOTHING",
        (order_id,),
    )
    for item in diff:
        conn.execute(OVERLAY_UPDATE_SQL[item["field"]], (item[which], order_id))


# ---------------------------------------------------------------- the shared checks


def _check_not_self_approval(user_id: str, proposal: Proposal) -> None:
    """Nobody approves their own proposal: every role, the admin too (business rule 6.8)."""
    if user_id == proposal.proposed_by:
        raise SelfApprovalError("Nobody may approve their own proposal.")


def _check_stage_still_allowed(clock, proposal: Proposal, lookup, policy) -> None:
    """Re-check the order NOW: the stage must still allow the action, and the cap must hold."""
    facts = lookup(proposal.order_id, clock)
    params = stored_params(proposal)
    try:
        validate_request(proposal.action_name, params, facts.stage, Role(proposal.proposer_role))
    except ActionRefusedError as error:
        if error.code == "stage_not_allowed":
            raise StaleProposalError(
                f"The order moved from {proposal.stage_at_proposal} to {facts.stage.value}.",
                stage_then=proposal.stage_at_proposal,
                stage_now=facts.stage.value,
            ) from error
        raise
    if proposal.action_name == ActionName.offer_compensation.value:
        check_compensation_amount(params["amount_brl"], facts.order_value_brl, policy)


def _evaluate_approval(conn, clock, user_id, proposal, lookup, policy) -> list:
    """The ONE set of approval checks, used by both the dry run and the real approval.

    Raises the first WorkflowError that blocks; otherwise returns the diff. Writes nothing.
    """
    if proposal is None:
        raise ProposalNotFoundError("The proposal does not exist.")
    if proposal.status != "pending":
        raise not_pending_error(proposal.status)
    if is_due(proposal.expires_at, clock):
        raise ProposalExpiredError("The proposal has expired.")
    _check_not_self_approval(user_id, proposal)
    _check_stage_still_allowed(clock, proposal, lookup, policy)
    diff = compute_diff(proposal, read_overlay(conn, proposal.order_id))
    if not diff:
        raise NoChangeError("The action would change nothing.")
    return diff


# ---------------------------------------------------------------- dry run


def dry_run_approval(conn, clock, user_id, proposal_id, lookup, policy) -> DryRunResult:
    """What approving WOULD do. Changes nothing except ONE approval_dry_run audit entry."""
    expire_due_proposals(conn, clock)
    log_inputs = {"proposal_id": loggable(proposal_id)}
    principal = permissions.authorize(
        conn, clock, user_id, "approve_action", str(proposal_id), log_inputs
    )
    begin_write(conn)
    try:
        proposal = load_proposal(conn, proposal_id)
        try:
            diff = _evaluate_approval(conn, clock, principal.user_id, proposal, lookup, policy)
            result = DryRunResult(would_succeed=True, blocking_codes=[], diff=diff)
        except WorkflowError as error:  # a refusal is the ANSWER of a dry run, not a failure
            result = DryRunResult(would_succeed=False, blocking_codes=[error.code], diff=[])
        audit.append_entry_in_transaction(
            conn, clock, principal.user_id, principal.role.value, "approval_dry_run",
            str(proposal_id), log_inputs, "info", result.model_dump(),
        )  # fmt: skip
        conn.execute("COMMIT")
    except BaseException:
        rollback_if_open(conn)
        raise
    return result


# ---------------------------------------------------------------- approval


def _check_key(idempotency_key) -> None:
    if not isinstance(idempotency_key, str) or not re.fullmatch(
        IDEMPOTENCY_KEY_PATTERN, idempotency_key
    ):
        raise ActionRefusedError("The idempotency key must be 1 to 64 letters, digits, _ or -.")


def _block_in_transaction(conn, clock, principal, proposal, error) -> None:
    """Mark the proposal blocked for good (decision_code = the error code). Caller logs."""
    conn.execute(
        "UPDATE proposals SET status = 'blocked', decided_by = ?, decided_at = ?, "
        "decision_code = ? WHERE proposal_id = ? AND status = 'pending'",
        (principal.user_id, audit.clock_text(clock), error.code, proposal.proposal_id),
    )


def _execute_in_transaction(conn, clock, principal, proposal, idempotency_key, diff):
    """Mark executed, insert the actions_taken row, apply the overlay, log. Caller commits."""
    now_text = audit.clock_text(clock)
    conn.execute(
        "UPDATE proposals SET status = 'executed', decided_by = ?, decided_at = ?, "
        "decision_code = 'approved' WHERE proposal_id = ? AND status = 'pending'",
        (principal.user_id, now_text, proposal.proposal_id),
    )
    next_id_row = conn.execute("SELECT COALESCE(MAX(action_id), 0) + 1 FROM actions_taken")
    action_id = next_id_row.fetchone()[0]
    try:
        conn.execute(
            f"INSERT INTO actions_taken ({', '.join(ACTION_COLUMNS)}) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'executed', NULL, NULL)",
            (action_id, proposal.proposal_id, idempotency_key, proposal.action_name,
             proposal.order_id, principal.user_id, now_text, audit.canonical_json(diff)),
        )  # fmt: skip
    except sqlite3.IntegrityError as error:
        # Only the two UNIQUE columns are turned into typed errors; anything else is re-raised.
        if "actions_taken.idempotency_key" in str(error):
            raise IdempotencyKeyReuseError("This idempotency key was already used.") from error
        if "actions_taken.proposal_id" in str(error):
            raise ProposalNotPendingError("Already executed.", code="executed") from error
        raise
    _apply_overlay(conn, proposal.order_id, diff, "after")
    audit.append_entry_in_transaction(
        conn, clock, principal.user_id, principal.role.value, "action_executed",
        str(proposal.proposal_id),
        {"proposal_id": proposal.proposal_id, "action_id": action_id,
         "idempotency_key": idempotency_key, "action_name": proposal.action_name,
         "order_id": proposal.order_id},
        "allowed", {"diff": diff},
    )  # fmt: skip
    return ApprovalResult(
        proposal_id=proposal.proposal_id, action_id=action_id, replayed=False, diff=diff
    )


def approve_proposal(
    conn, clock, user_id, proposal_id, idempotency_key, lookup, policy
) -> ApprovalResult:
    """Approve and execute (record) a pending proposal, or log the refusal and raise."""
    expire_due_proposals(conn, clock)
    log_inputs = {
        "proposal_id": loggable(proposal_id),
        "idempotency_key": loggable(idempotency_key),
    }
    principal = permissions.authorize(
        conn, clock, user_id, "approve_action", str(proposal_id), log_inputs
    )
    actor, role, subject = principal.user_id, principal.role.value, str(proposal_id)

    begin_write(conn)  # the write lock is taken BEFORE the proposal is read
    try:
        proposal = None
        try:
            _check_key(idempotency_key)
            proposal = load_proposal(conn, proposal_id)
            if proposal is None:
                raise ProposalNotFoundError(f"Proposal {proposal_id!r} does not exist.")
            stored = _action_with_key(conn, idempotency_key)
            if stored is not None and stored.proposal_id == proposal.proposal_id:
                # The same approval again: return the stored result, perform nothing.
                result = ApprovalResult(
                    proposal_id=stored.proposal_id, action_id=stored.action_id, replayed=True,
                    diff=json.loads(stored.diff_json),
                )  # fmt: skip
                audit.append_entry_in_transaction(
                    conn, clock, actor, role, "approval_replayed", subject, log_inputs, "info",
                    result.model_dump(),
                )  # fmt: skip
                conn.execute("COMMIT")
                return result
            if stored is not None:
                raise IdempotencyKeyReuseError(
                    f"Key already used for proposal {stored.proposal_id}."
                )
            diff = _evaluate_approval(conn, clock, actor, proposal, lookup, policy)
        except ProposalExpiredError as error:
            if proposal.status == "pending":  # expiry reached: record it before refusing
                mark_expired_in_transaction(conn, clock, proposal.proposal_id, proposal.expires_at)
            log_refusal_and_commit(
                conn, clock, actor, role, "approval_refused", subject, log_inputs, error
            )
            raise
        except BLOCKING_ERRORS as error:
            _block_in_transaction(conn, clock, principal, proposal, error)
            log_refusal_and_commit(
                conn, clock, actor, role, "proposal_blocked", subject, log_inputs, error
            )
            raise
        except WorkflowError as error:
            log_refusal_and_commit(
                conn, clock, actor, role, "approval_refused", subject, log_inputs, error
            )
            raise
        result = _execute_in_transaction(conn, clock, principal, proposal, idempotency_key, diff)
        conn.execute("COMMIT")
    except BaseException:
        rollback_if_open(conn)  # nothing half-done: every change of this approval is undone
        raise
    return result


# ---------------------------------------------------------------- rollback


def _check_rollback(conn, action: ActionTaken | None) -> list:
    """Raise if the action cannot be rolled back; otherwise return its diff."""
    if action is None:
        raise RollbackNotAllowedError("The action does not exist.", code="action_not_found")
    if action.status != "executed":
        raise RollbackNotAllowedError("The action was already rolled back.")
    diff = json.loads(action.diff_json)
    overlay = read_overlay(conn, action.order_id)
    for item in diff:
        if overlay[item["field"]] != item["after"]:
            raise RollbackConflictError(
                f"{item['field']} was changed after this action; it cannot be undone safely."
            )
    return diff


def rollback_action(conn, clock, user_id, action_id, note) -> ActionTaken:
    """Undo an executed action: restore the overlay's "before" values. Needs approve_action.

    No stage check: undoing only restores our own record. The proposal stays "executed".
    """
    expire_due_proposals(conn, clock)
    log_inputs = {"action_id": loggable(action_id), "note": loggable(note)}
    principal = permissions.authorize(
        conn, clock, user_id, "approve_action", str(action_id), log_inputs
    )
    actor, role, subject = principal.user_id, principal.role.value, str(action_id)

    begin_write(conn)
    try:
        action = load_action(conn, action_id)
        try:
            diff = _check_rollback(conn, action)
        except WorkflowError as error:
            log_refusal_and_commit(
                conn, clock, actor, role, "rollback_refused", subject, log_inputs, error
            )
            raise
        _apply_overlay(conn, action.order_id, diff, "before")
        conn.execute(
            "UPDATE actions_taken SET status = 'rolled_back', rolled_back_by = ?, "
            "rolled_back_at = ? WHERE action_id = ? AND status = 'executed'",
            (actor, audit.clock_text(clock), action.action_id),
        )
        audit.append_entry_in_transaction(
            conn, clock, actor, role, "action_rolled_back", subject, log_inputs, "allowed",
            {"proposal_id": action.proposal_id, "restored": diff},
        )  # fmt: skip
        conn.execute("COMMIT")
    except BaseException:
        rollback_if_open(conn)
        raise
    return load_action(conn, action.action_id)
