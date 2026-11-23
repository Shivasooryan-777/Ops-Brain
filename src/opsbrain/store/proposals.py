"""Proposals: anyone with propose_action may PROPOSE an action; nothing is executed here.

Rules (business rules 6.5 and 6.8):
- The action must be allowed at the order's CURRENT stage (checked by the ontology registry).
- A compensation must stay under the cap of the approval policy.
- At most one pending proposal per order and action.
- A proposal expires after the policy's number of hours (pretend time).
Every refusal is written to the audit log INSIDE the transaction, the transaction is COMMITTED,
and only THEN is the typed error raised, so the refusal entry is never rolled back.
"""

import json
from datetime import datetime, timedelta
from enum import Enum

from pydantic import BaseModel, ConfigDict, ValidationError

from opsbrain.ontology.actions import (
    ActionName,
    Role,
    RoleNotAllowedError,
    StageNotAllowedError,
    UnknownActionError,
    validate_action_request,
)
from opsbrain.store import audit, permissions
from opsbrain.store.policy import ApprovalPolicy, check_compensation_amount, money_text
from opsbrain.store.workflow_errors import (
    ActionRefusedError,
    DuplicatePendingProposalError,
    ProposalExpiredError,
    ProposalNotFoundError,
    ProposalNotPendingError,
    WorkflowError,
)
from opsbrain.store.workflow_schema import PROPOSAL_STATUSES

SYSTEM_ACTOR = "system"

# Refusal codes that mean "the request itself was malformed" (outcome "error" in the log).
# Every other refusal is a rule saying no (outcome "denied").
MALFORMED_CODES = ("invalid_input", "unknown_action", "order_not_found", "proposal_not_found",
                   "action_not_found")  # fmt: skip

PROPOSAL_COLUMNS = (
    "proposal_id", "action_name", "order_id", "params_json", "reason", "proposed_by",
    "proposer_role", "proposed_at", "expires_at", "stage_at_proposal", "status", "decided_by",
    "decided_at", "decision_code",
)  # fmt: skip


class Proposal(BaseModel):
    """One row of the proposals table."""

    model_config = ConfigDict(frozen=True)

    proposal_id: int
    action_name: str
    order_id: str
    params_json: str
    reason: str
    proposed_by: str
    proposer_role: str
    proposed_at: str
    expires_at: str
    stage_at_proposal: str
    status: str
    decided_by: str | None
    decided_at: str | None
    decision_code: str | None


# ---------------------------------------------------------------- small shared helpers


def begin_write(conn) -> None:
    """Start a write transaction (takes the write lock now). Refuses if one is already open."""
    if conn.in_transaction:
        raise audit.AuditTransactionError("A transaction is already open.")
    conn.execute("BEGIN IMMEDIATE")


def rollback_if_open(conn) -> None:
    if conn.in_transaction:
        conn.execute("ROLLBACK")


def text_of(value) -> str:
    """An action name (or any value) as plain text."""
    return value.value if isinstance(value, Enum) else str(value)


def is_due(expires_at: str, clock) -> bool:
    """True when the clock's now is at or after the expiry time (exactly at expiry = expired)."""
    return clock.now() >= datetime.fromisoformat(expires_at)


def error_result(error: WorkflowError) -> dict:
    """What the audit log stores about a refusal."""
    result = {"code": error.code, "message": str(error)}
    if hasattr(error, "stage_then"):
        result["stage_then"] = error.stage_then
        result["stage_now"] = error.stage_now
    return result


def log_refusal_and_commit(conn, clock, actor, role, event_type, subject, inputs, error) -> None:
    """Log the refusal inside the OPEN transaction, then COMMIT it. The caller raises after."""
    outcome = "error" if error.code in MALFORMED_CODES else "denied"
    audit.append_entry_in_transaction(
        conn, clock, actor, role, event_type, subject, inputs, outcome, error_result(error)
    )
    conn.execute("COMMIT")


def loggable(value):
    """The value itself if the audit log can store it, else only its type name.

    Values the log cannot store are never valid action inputs, so the request is refused anyway.
    The type name (never repr) is used so that no hidden secret leaks into the log.
    """
    try:
        audit.canonical_json(value)
    except (TypeError, ValueError):
        return {"unloggable_value_of_type": type(value).__name__}
    return value


def not_pending_error(status: str) -> ProposalNotPendingError:
    """The error for a proposal that is no longer pending (code = its status)."""
    if status == "expired":
        return ProposalExpiredError("The proposal has expired.")
    return ProposalNotPendingError(f"The proposal is {status}, not pending.", code=status)


def load_proposal(conn, proposal_id) -> Proposal | None:
    row = conn.execute(
        f"SELECT {', '.join(PROPOSAL_COLUMNS)} FROM proposals WHERE proposal_id = ?",
        (proposal_id,),
    ).fetchone()
    return None if row is None else Proposal(**dict(zip(PROPOSAL_COLUMNS, row)))


def validate_request(action_name, params, stage, role: Role):
    """Run the ontology's validate_action_request and turn its errors into ActionRefusedError."""
    try:
        return validate_action_request(action_name, params, stage, role)
    except UnknownActionError as error:
        raise ActionRefusedError(str(error), code="unknown_action") from error
    except StageNotAllowedError as error:
        raise ActionRefusedError(str(error), code="stage_not_allowed") from error
    except RoleNotAllowedError as error:
        raise ActionRefusedError(str(error), code="role_not_allowed") from error
    except ValidationError as error:
        raise ActionRefusedError(f"Invalid inputs: {error.error_count()} problem(s)") from error


# ---------------------------------------------------------------- expiry


def mark_expired_in_transaction(conn, clock, proposal_id: int, expires_at: str) -> None:
    """Mark one pending proposal expired and log it (actor "system"). Caller holds the transaction."""
    conn.execute(
        "UPDATE proposals SET status = 'expired', decided_by = ?, decided_at = ?, "
        "decision_code = 'expired' WHERE proposal_id = ? AND status = 'pending'",
        (SYSTEM_ACTOR, audit.clock_text(clock), proposal_id),
    )
    audit.append_entry_in_transaction(
        conn, clock, SYSTEM_ACTOR, SYSTEM_ACTOR, "proposal_expired", str(proposal_id),
        {"proposal_id": proposal_id, "expires_at": expires_at}, "info", {"status": "expired"},
    )  # fmt: skip


def expire_due_proposals(conn, clock) -> list:
    """Mark every pending proposal whose expiry time has been reached as expired.

    Returns the ids that were expired now. Called at the start of every workflow function.
    """
    begin_write(conn)
    try:
        rows = conn.execute(
            "SELECT proposal_id, expires_at FROM proposals WHERE status = 'pending' "
            "ORDER BY proposal_id"
        ).fetchall()
        expired = []
        for proposal_id, expires_at in rows:
            if is_due(expires_at, clock):
                mark_expired_in_transaction(conn, clock, proposal_id, expires_at)
                expired.append(proposal_id)
        conn.execute("COMMIT")
    except BaseException:
        rollback_if_open(conn)
        raise
    return expired


# ---------------------------------------------------------------- proposing


def _check_new_proposal(conn, clock, principal, action_text, params, lookup, policy):
    """All the checks of a new proposal, in the fixed order. Returns (facts, validated request)."""
    if not isinstance(params, dict):
        raise ActionRefusedError("params must be a dictionary of inputs.")
    order_id = params.get("order_id")
    if not isinstance(order_id, str) or not order_id.strip():
        raise ActionRefusedError("params must contain a non-empty order_id.")
    facts = lookup(order_id.strip(), clock)  # raises OrderNotFoundError for an unknown order
    request = validate_request(action_text, params, facts.stage, principal.role)
    if request.action == ActionName.offer_compensation:
        check_compensation_amount(request.inputs.amount_brl, facts.order_value_brl, policy)
    pending = conn.execute(
        "SELECT proposal_id FROM proposals WHERE order_id = ? AND action_name = ? "
        "AND status = 'pending'",
        (request.inputs.order_id, request.action.value),
    ).fetchone()
    if pending is not None:
        raise DuplicatePendingProposalError(
            f"Proposal {pending[0]} for this order and action is still pending."
        )
    return facts, request


def _stored_params(request) -> dict:
    """The validated inputs as plain values; money as text with exactly 2 decimals."""
    params = request.inputs.model_dump()
    if "amount_brl" in params:
        params["amount_brl"] = money_text(params["amount_brl"])
    return params


def _insert_proposal(conn, clock, principal, facts, request, policy: ApprovalPolicy) -> int:
    """Insert the pending proposal. The caller holds the transaction. Returns the new id."""
    next_id_row = conn.execute("SELECT COALESCE(MAX(proposal_id), 0) + 1 FROM proposals")
    proposal_id = next_id_row.fetchone()[0]
    start = clock.now().replace(microsecond=0)
    expires = start + timedelta(hours=policy.proposal_ttl_hours)
    conn.execute(
        f"INSERT INTO proposals ({', '.join(PROPOSAL_COLUMNS)}) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', NULL, NULL, NULL)",
        (proposal_id, request.action.value, request.inputs.order_id,
         audit.canonical_json(_stored_params(request)), request.inputs.reason,
         principal.user_id, principal.role.value, start.isoformat(timespec="seconds"),
         expires.isoformat(timespec="seconds"), facts.stage.value),
    )  # fmt: skip
    return proposal_id


def propose_action(conn, clock, user_id, action_name, params, lookup, policy) -> Proposal:
    """Create a PENDING proposal, or log the refusal and raise a typed error."""
    expire_due_proposals(conn, clock)
    action_text = text_of(action_name)
    log_inputs = {"action_name": action_text, "params": loggable(params)}
    principal = permissions.authorize(
        conn, clock, user_id, "propose_action", action_text, log_inputs
    )  # a denial is logged by authorize itself

    begin_write(conn)
    try:
        try:
            facts, request = _check_new_proposal(
                conn, clock, principal, action_text, params, lookup, policy
            )
        except WorkflowError as error:
            log_refusal_and_commit(
                conn, clock, principal.user_id, principal.role.value, "proposal_refused",
                action_text, log_inputs, error,
            )  # fmt: skip
            raise
        proposal_id = _insert_proposal(conn, clock, principal, facts, request, policy)
        proposal = load_proposal(conn, proposal_id)
        audit.append_entry_in_transaction(
            conn, clock, principal.user_id, principal.role.value, "proposal_created",
            action_text, log_inputs, "allowed",
            {"proposal_id": proposal_id, "status": "pending", "stage": proposal.stage_at_proposal,
             "expires_at": proposal.expires_at},
        )  # fmt: skip
        conn.execute("COMMIT")
    except BaseException:
        rollback_if_open(conn)
        raise
    return proposal


# ---------------------------------------------------------------- reading


def list_proposals(conn, clock, user_id, status=None) -> list:
    """All proposals (or those with one status), ordered by id. Needs read_data."""
    expire_due_proposals(conn, clock)
    permissions.authorize(conn, clock, user_id, "read_data", "proposals", {"status": status})
    if status is not None and status not in PROPOSAL_STATUSES:
        raise ValueError(f"Unknown proposal status: {status!r}")
    sql = f"SELECT {', '.join(PROPOSAL_COLUMNS)} FROM proposals"
    if status is None:
        rows = conn.execute(sql + " ORDER BY proposal_id").fetchall()
    else:
        rows = conn.execute(sql + " WHERE status = ? ORDER BY proposal_id", (status,)).fetchall()
    return [Proposal(**dict(zip(PROPOSAL_COLUMNS, row))) for row in rows]


def get_proposal(conn, clock, user_id, proposal_id) -> Proposal:
    """One proposal. Needs read_data. Raises ProposalNotFoundError if there is none."""
    expire_due_proposals(conn, clock)
    permissions.authorize(
        conn, clock, user_id, "read_data", str(proposal_id), {"proposal_id": loggable(proposal_id)}
    )
    proposal = load_proposal(conn, proposal_id)
    if proposal is None:
        raise ProposalNotFoundError(f"Proposal {proposal_id!r} does not exist.")
    return proposal


def stored_params(proposal: Proposal) -> dict:
    """The proposal's stored inputs as a dict."""
    return json.loads(proposal.params_json)


# ---------------------------------------------------------------- rejecting


def reject_proposal(conn, clock, user_id, proposal_id, note) -> Proposal:
    """Reject a pending proposal. Needs approve_action. The proposer may withdraw their own
    proposal (withdrawing is not approving): decision_code "withdrawn" instead of "rejected"."""
    expire_due_proposals(conn, clock)
    log_inputs = {
        "operation": "reject",
        "proposal_id": loggable(proposal_id),
        "note": loggable(note),
    }
    principal = permissions.authorize(
        conn, clock, user_id, "approve_action", str(proposal_id), log_inputs
    )

    begin_write(conn)
    try:
        try:
            proposal = load_proposal(conn, proposal_id)
            if proposal is None:
                raise ProposalNotFoundError(f"Proposal {proposal_id!r} does not exist.")
            if proposal.status != "pending":
                raise not_pending_error(proposal.status)
        except WorkflowError as error:
            log_refusal_and_commit(
                conn, clock, principal.user_id, principal.role.value, "approval_refused",
                str(proposal_id), log_inputs, error,
            )  # fmt: skip
            raise
        code = "withdrawn" if principal.user_id == proposal.proposed_by else "rejected"
        conn.execute(
            "UPDATE proposals SET status = 'rejected', decided_by = ?, decided_at = ?, "
            "decision_code = ? WHERE proposal_id = ? AND status = 'pending'",
            (principal.user_id, audit.clock_text(clock), code, proposal.proposal_id),
        )
        audit.append_entry_in_transaction(
            conn, clock, principal.user_id, principal.role.value, "proposal_rejected",
            str(proposal.proposal_id), log_inputs, "allowed",
            {"status": "rejected", "decision_code": code},
        )  # fmt: skip
        conn.execute("COMMIT")
    except BaseException:
        rollback_if_open(conn)
        raise
    return load_proposal(conn, proposal.proposal_id)
