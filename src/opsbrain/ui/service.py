"""The UI service layer (Session 5.1): a thin, testable layer between a future screen and the
existing system. It adds NO business logic.

Each view is a plain function that takes the acting user id (from the caller, never from the
screen's form fields as a role) and returns plain data (dicts and lists) for display:
(a) risk_table      -> the existing top_risky_orders tool, through the dispatcher run_tool
(b) approval_queue  -> store.proposals.list_proposals (pending only)
    approve, reject -> store.approvals.approve_proposal and store.proposals.reject_proposal
(c) audit_view      -> permissions.authorize("view_audit"), audit.list_entries, audit.verify_chain
(d) new_chat_session and chat_turn -> the existing Assistant (the screen passes the model in)

Rules kept here:
- Permissions are decided ONLY by the existing code (permissions.authorize reads the role from
  the stored user row). A denial is logged by that code; here it becomes {"status": "denied"}.
- A workflow refusal (self-approval, expiry, stage changed, ...) is logged by the existing code;
  here it becomes {"status": "refused", "code": ...}.
- The pretend clock comes from config.DEMO_NOW (demo_clock); the real clock is never read.
- Every view returns only the fields it names below, so no customer, review, payment or zip field
  and no stored log inputs can reach the screen.
- No model client, no network and no screen library are used or created here.
"""

from dataclasses import dataclass, field
from datetime import datetime

from opsbrain import config
from opsbrain.agent.assistant import DENIED_TEXT, Assistant, AssistantLimits
from opsbrain.agent.dispatcher import run_tool
from opsbrain.agent.tool_types import DEFAULT_TOP_N
from opsbrain.clock import PretendClock
from opsbrain.store import approvals, audit, permissions, proposals
from opsbrain.store.permissions import PermissionDeniedError
from opsbrain.store.workflow_errors import WorkflowError

# The fields each view shows (nothing else is copied from the underlying results).
RISK_ROW_FIELDS = ("rank", "order_id", "probability", "stage", "checkpoint", "customer_state")
RISK_SUMMARY_FIELDS = ("stage", "checkpoint", "model_version", "candidates", "scored", "unscored")
QUEUE_FIELDS = ("proposal_id", "action_name", "order_id", "reason", "proposed_by",
                "proposer_role", "proposed_at", "expires_at", "stage_at_proposal")  # fmt: skip
AUDIT_FIELDS = ("seq", "at", "actor_user_id", "actor_role", "event_type", "subject", "outcome")
CHAIN_FIELDS = ("ok", "entries_checked", "first_bad_seq", "reason", "triggers_ok", "head_seq",
                "head_hash")  # fmt: skip

DEFAULT_AUDIT_ROWS = 20
SECONDS_PER_HOUR = 3600
IDEMPOTENCY_PREFIX = "ui_p"  # owner decision Q6: the default key is ui_p<proposal_id>


# ---------------------------------------------------------------- shared helpers


def demo_clock() -> PretendClock:
    """The pretend clock at the configured pretend now (config.DEMO_NOW)."""
    return PretendClock(config.DEMO_NOW)


def _denied(view: str, error: PermissionDeniedError) -> dict:
    """A denial (already logged by permissions.authorize)."""
    return {"view": view, "status": "denied", "reason": error.reason,
            "message": f"Permission denied ({error.reason})."}  # fmt: skip


def _refused(view: str, error: WorkflowError) -> dict:
    """A workflow refusal (already logged by the workflow code)."""
    return {"view": view, "status": "refused", "code": error.code, "message": str(error)}


def _invalid(view: str, message: str) -> dict:
    return {"view": view, "status": "error", "reason_code": "invalid_arguments",
            "message": message}  # fmt: skip


def _is_row_limit(value) -> bool:
    """A whole number from 1 to config.TOOL_MAX_ROWS (True and False do not count as numbers)."""
    if isinstance(value, bool) or not isinstance(value, int):
        return False
    return 1 <= value <= config.TOOL_MAX_ROWS


def _pick(source: dict, names) -> dict:
    """Only the named fields of a dict (a missing field becomes None)."""
    return {name: source.get(name) for name in names}


# ---------------------------------------------------------------- (a) risk table


def risk_table(conn, clock, user_id, deps, n=DEFAULT_TOP_N, stage="WITH_COURIER",
               customer_state=None) -> dict:  # fmt: skip
    """The n riskiest in-flight orders of one stage, through the existing tool path.

    n above config.TOOL_MAX_ROWS is refused by the tool's own argument check (never cut here).
    """
    args = {"stage": stage, "n": n}
    if customer_state is not None:
        args["customer_state"] = customer_state
    result = run_tool(conn, clock, user_id, "top_risky_orders", args, deps)
    view = {"view": "risk_table", "status": result.status, "as_of": result.as_of,
            "reason_code": result.reason_code, "message": result.message,
            "notes": list(result.notes), "summary": {}, "rows": []}  # fmt: skip
    if result.status == "refused" and result.reason_code == "permission_denied":
        view["status"] = "denied"  # the denial was logged by authorize
    if result.status == "ok" and isinstance(result.data, dict):
        view["summary"] = _pick(result.data, RISK_SUMMARY_FIELDS)
        view["rows"] = [_pick(row, RISK_ROW_FIELDS) for row in result.data.get("rows", [])]
    return view


# ---------------------------------------------------------------- (b) approval queue


def hours_until(expires_at: str, clock) -> float:
    """Pretend hours from the clock's now until expires_at (one decimal; negative if past)."""
    seconds = (datetime.fromisoformat(expires_at) - clock.now()).total_seconds()
    return round(seconds / SECONDS_PER_HOUR, 1)


def expiry_text(expires_at: str, clock) -> str:
    """The expiry in pretend hours, for display."""
    hours = hours_until(expires_at, clock)
    if hours <= 0:
        return f"Expired (pretend time {expires_at})."
    return f"Expires in {hours:g} pretend hours (at pretend time {expires_at})."


def _queue_row(proposal, clock) -> dict:
    row = _pick(proposal.model_dump(), QUEUE_FIELDS)
    row["amount_brl"] = proposals.stored_params(proposal).get("amount_brl")
    row["expires_in_hours"] = hours_until(proposal.expires_at, clock)
    row["expiry_text"] = expiry_text(proposal.expires_at, clock)
    return row


def approval_queue(conn, clock, user_id) -> dict:
    """Pending proposals (the existing list_proposals expires due ones first; needs read_data)."""
    try:
        pending = proposals.list_proposals(conn, clock, user_id, status="pending")
    except PermissionDeniedError as denied:
        return _denied("approval_queue", denied)
    return {"view": "approval_queue", "status": "ok", "as_of": audit.clock_text(clock),
            "rows": [_queue_row(proposal, clock) for proposal in pending]}  # fmt: skip


def default_idempotency_key(proposal_id) -> str:
    """ui_p<proposal_id>: a second approval of the same proposal replays, never runs twice."""
    return f"{IDEMPOTENCY_PREFIX}{proposal_id}"


def approve(conn, clock, user_id, proposal_id, deps, idempotency_key=None) -> dict:
    """Approve through the EXISTING approve_proposal (self-approval, expiry, stage re-check and
    idempotency are all decided there)."""
    key = default_idempotency_key(proposal_id) if idempotency_key is None else idempotency_key
    try:
        result = approvals.approve_proposal(conn, clock, user_id, proposal_id, key, deps.lookup,
                                            deps.policy)  # fmt: skip
    except PermissionDeniedError as denied:
        return _denied("approve", denied)
    except WorkflowError as refusal:
        return _refused("approve", refusal)
    return {"view": "approve", "status": "ok", "proposal_id": result.proposal_id,
            "action_id": result.action_id, "replayed": result.replayed,
            "diff": [dict(item) for item in result.diff]}  # fmt: skip


def reject(conn, clock, user_id, proposal_id, note="") -> dict:
    """Reject (or, for the proposer, withdraw) through the EXISTING reject_proposal."""
    try:
        proposal = proposals.reject_proposal(conn, clock, user_id, proposal_id, note)
    except PermissionDeniedError as denied:
        return _denied("reject", denied)
    except WorkflowError as refusal:
        return _refused("reject", refusal)
    return {"view": "reject", "status": "ok", "proposal_id": proposal.proposal_id,
            "proposal_status": proposal.status, "decision_code": proposal.decision_code}  # fmt: skip


# ---------------------------------------------------------------- (c) audit view


def audit_view(conn, clock, user_id, limit=DEFAULT_AUDIT_ROWS) -> dict:
    """The newest `limit` log entries (newest first, summary fields only) and the result of the
    existing chain verification. Needs view_audit (owner decision Q2)."""
    try:
        permissions.authorize(conn, clock, user_id, "view_audit", "audit_log",
                              {"limit": proposals.loggable(limit)})  # fmt: skip
    except PermissionDeniedError as denied:
        return _denied("audit", denied)
    if not _is_row_limit(limit):
        return _invalid("audit", f"limit must be a whole number from 1 to {config.TOOL_MAX_ROWS}.")
    check = audit.verify_chain(conn)
    head_seq, _ = audit.get_chain_head(conn)
    entries = audit.list_entries(conn, after_seq=max(head_seq - limit, 0), limit=limit)
    rows = [_pick(entry, AUDIT_FIELDS) for entry in reversed(entries)]
    return {"view": "audit", "status": "ok", "as_of": audit.clock_text(clock),
            "chain": _pick(check.model_dump(), CHAIN_FIELDS), "rows": rows}  # fmt: skip


# ---------------------------------------------------------------- (d) chat


@dataclass
class ChatSession:
    """One screen session: ONE Assistant (so its session call budget holds across turns) and the
    tool calls of the current turn, recorded by a pass-through wrapper around run_tool."""

    assistant: Assistant | None = None
    tool_calls: list = field(default_factory=list)


def new_chat_session(conn, clock, llm, deps, session_call_budget=None,
                     secrets_to_block=()) -> ChatSession:  # fmt: skip
    """Create the session once per screen session. The screen builds and passes `llm`."""
    session = ChatSession()

    def recording_runner(conn_, clock_, user_id, tool_name, raw_args, deps_):
        """Calls the existing run_tool unchanged and only records its tool and status."""
        result = run_tool(conn_, clock_, user_id, tool_name, raw_args, deps_)
        session.tool_calls.append({"tool": result.tool, "status": result.status,
                                   "reason_code": result.reason_code})  # fmt: skip
        return result

    limits = None
    if session_call_budget is not None:
        limits = AssistantLimits(session_call_budget=session_call_budget)
    session.assistant = Assistant(conn, clock, llm, deps, limits,
                                  secrets_to_block=secrets_to_block,
                                  tool_runner=recording_runner)  # fmt: skip
    return session


def chat_turn(session: ChatSession, user_id, question, history=()) -> dict:
    """One question through the existing assistant: the answer text, the tools used and the
    status of each tool call of this turn."""
    session.tool_calls.clear()
    answer = session.assistant.ask(user_id, question, history)
    denied = answer.status == "refused" and answer.text == DENIED_TEXT
    return {"view": "chat", "status": "denied" if denied else answer.status,
            "answer_status": answer.status, "text": answer.text,
            "tools_used": list(answer.tools_used),
            "tool_calls": [dict(call) for call in session.tool_calls],
            "model_calls": answer.model_calls}  # fmt: skip
