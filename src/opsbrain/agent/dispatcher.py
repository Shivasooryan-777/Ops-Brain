"""The ONE entry point for tools: run_tool. It never raises; every failure becomes a ToolResult.

Order of work for every call:
1 unknown tool name -> error "unknown_tool" (logged);
2 permission check in code with authorize (a denial is logged by authorize itself);
3 argument validation with the tool's Pydantic model -> error "invalid_arguments" (logged);
4 run the tool: a workflow refusal -> "refused" with the same code; anything unexpected ->
  error "internal_error" with a generic message (only the error's type name is logged);
5 exactly ONE audit entry per call. The log holds a summary and a SHA-256 of the data, never the
  rows. propose_action results are logged by the workflow itself (proposal_created/refused).
6 fail closed: if the log entry cannot be written, the answer is "audit_unavailable", no data.
The acting user_id comes only from the caller of run_tool (code), never from the arguments.
"""

import hashlib
from dataclasses import dataclass

from pydantic import BaseModel, ValidationError

from opsbrain.agent import tools
from opsbrain.agent.tool_types import (
    TOOL_NAMES,
    GetOrderArgs,
    GetRiskScoreArgs,
    GetSellerStatsArgs,
    ListInflightOrdersArgs,
    ProposeActionArgs,
    SearchOrdersArgs,
    ToolContext,
    ToolResult,
    ToolSpec,
    TopRiskyOrdersArgs,
)
from opsbrain.store import audit, permissions, users
from opsbrain.store.permissions import PermissionDeniedError
from opsbrain.store.proposals import loggable
from opsbrain.store.workflow_errors import WorkflowError

UNKNOWN_ROLE = "unknown"
PROPOSE_TOOL = "propose_action"

# How the status of a result is written as the outcome of its log entry.
OUTCOME_OF_STATUS = {
    "ok": "allowed",
    "cannot_answer": "info",
    "error": "error",
    "refused": "denied",
}


@dataclass(frozen=True)
class ToolEntry:
    function: object
    args_model: type[BaseModel]
    permission: str
    description: str


TOOLS = {
    "search_orders": ToolEntry(
        tools.search_orders,
        SearchOrdersArgs,
        "read_data",
        "Find orders purchased on or before the pretend now by customer state, seller and/or "
        "purchase date range (at least one filter). Returns at most `limit` orders, newest first, "
        "each with id, stage, purchase time, promised delivery date and customer state, plus the "
        "total number of matches. Never shows anything that happened after the pretend now.",
    ),
    "get_order": ToolEntry(
        tools.get_order,
        GetOrderArgs,
        "read_data",
        "One order as known at the pretend now: stage, purchase time, promised delivery date, "
        "hand-over time (only if it has happened), customer state, seller ids, item count, order "
        "value in BRL and days until the promised date. Unknown or not-yet-placed orders give "
        "cannot_answer. No delivery time, final status or late flag is ever shown.",
    ),
    "get_seller_stats": ToolEntry(
        tools.get_seller_stats,
        GetSellerStatsArgs,
        "read_data",
        "A seller's delivery history: labeled orders delivered strictly before the pretend now, "
        "how many were late, and the late rate (null with no history). Few orders make the rate "
        "noisy, so the count is always given.",
    ),
    "get_risk_score": ToolEntry(
        tools.get_risk_score,
        GetRiskScoreArgs,
        "read_data",
        "The model-of-record probability that an in-flight order will be late: checkpoint A for "
        "PLACED orders, B for orders with the courier; with the top 5 feature contributions (not "
        "causes). Orders that are not in flight give cannot_answer.",
    ),
    "list_inflight_orders": ToolEntry(
        tools.list_inflight_orders,
        ListInflightOrdersArgs,
        "read_data",
        "Orders in flight (PLACED or WITH_COURIER) at the pretend now, optionally for one stage "
        "and/or customer state. Returns at most `limit` orders, newest first, plus the total and "
        "the counts by stage.",
    ),
    "top_risky_orders": ToolEntry(
        tools.top_risky_orders,
        TopRiskyOrdersArgs,
        "read_data",
        "The n in-flight orders of one stage with the highest model-of-record probability of "
        "being late, ranked; with how many candidates there were, how many were scored and ranked, "
        "and how many the model could not score. Use the ranking, not the absolute probability.",
    ),
    "propose_action": ToolEntry(
        tools.propose_action,
        ProposeActionArgs,
        "propose_action",
        "PROPOSE one action for an order (flag_order_for_review, nudge_seller, warn_customer, "
        "offer_compensation with amount_brl). It only creates a pending proposal; nothing is "
        "done until a different authorised human approves it. The stage and cap rules apply.",
    ),
}


# ---------------------------------------------------------------- the catalog


def tool_catalog() -> list:
    """The seven tools, in TOOL_NAMES order, with their JSON input schema."""
    return [
        ToolSpec(
            name=name,
            description=TOOLS[name].description,
            permission=TOOLS[name].permission,
            input_schema=TOOLS[name].args_model.model_json_schema(),
        )
        for name in TOOL_NAMES
    ]


# ---------------------------------------------------------------- small helpers


def _result(tool, clock, status, code, message) -> ToolResult:
    return ToolResult(tool=tool, status=status, as_of=audit.clock_text(clock), reason_code=code,
                      message=message)  # fmt: skip


def data_sha256(data) -> str:
    """SHA-256 of the canonical JSON text of the data (what the log keeps instead of the rows)."""
    return hashlib.sha256(audit.canonical_json(data).encode("utf-8")).hexdigest()


def _summary(result: ToolResult) -> dict:
    return {
        "status": result.status,
        "reason_code": result.reason_code,
        "row_count": result.row_count,
        "sources": [source.model_dump() for source in result.sources],
        "data_sha256": data_sha256(result.data),
    }


def _log_and_return(conn, clock, actor, role, subject, inputs, result) -> ToolResult:
    """Write the ONE tool_call entry. If that fails, fail closed: no log, no answer."""
    try:
        audit.append_entry(conn, clock, actor, role, "tool_call", subject, inputs,
                           OUTCOME_OF_STATUS[result.status], _summary(result))  # fmt: skip
    except Exception:  # noqa: BLE001 - fail closed: ANY logging failure withholds the answer
        return _result(result.tool, clock, "error", "audit_unavailable",
                       "The audit log is unavailable, so no answer can be given.")  # fmt: skip
    return result


def _plain_problems(error: ValidationError) -> str:
    """The field problems in plain words (never the rejected values, never a stack trace)."""
    parts = []
    for problem in error.errors():
        field = ".".join(str(part) for part in problem["loc"]) or "arguments"
        parts.append(f"{field}: {problem['msg']}")
    return "Invalid arguments. " + "; ".join(parts)


def _actor_for_unknown_tool(conn, user_id) -> tuple:
    """The stored user and role if the user exists, else the claimed id and role "unknown"."""
    user = users.get_user(conn, user_id) if isinstance(user_id, str) else None
    if user is not None:
        return user.user_id, user.role.value
    return (user_id if isinstance(user_id, str) else "(not text)"), UNKNOWN_ROLE


# ---------------------------------------------------------------- run_tool


def _run(conn, clock, user_id, tool_name, raw_args, deps) -> ToolResult:
    entry = TOOLS.get(tool_name) if isinstance(tool_name, str) else None

    # 1 unknown tool (the name is logged inside the inputs, through the size cap and redaction)
    if entry is None:
        actor, role = _actor_for_unknown_tool(conn, user_id)
        result = _result("unknown_tool", clock, "error", "unknown_tool",
                         "There is no tool with this name.")  # fmt: skip
        inputs = {"tool_name": loggable(tool_name), "args": loggable(raw_args)}
        return _log_and_return(conn, clock, actor, role, "unknown_tool", inputs, result)

    # 2 permission, decided in code (a denial is already logged by authorize)
    try:
        principal = permissions.authorize(
            conn, clock, user_id, entry.permission, tool_name, loggable(raw_args)
        )
    except PermissionDeniedError as denied:
        return _result(tool_name, clock, "refused", "permission_denied",
                       f"Permission denied ({denied.reason}).")  # fmt: skip
    actor, role = principal.user_id, principal.role.value

    # 3 argument validation
    try:
        args = entry.args_model.model_validate(raw_args)
    except ValidationError as error:
        result = _result(tool_name, clock, "error", "invalid_arguments", _plain_problems(error))
        inputs = {"raw_args": loggable(raw_args)}
        return _log_and_return(conn, clock, actor, role, tool_name, inputs, result)
    inputs = args.model_dump(mode="json")

    # 4 run the tool
    ctx = ToolContext(conn=conn, clock=clock, user_id=principal.user_id, deps=deps)
    try:
        result = entry.function(ctx, args)
    except PermissionDeniedError as denied:  # already logged by authorize
        return _result(tool_name, clock, "refused", "permission_denied",
                       f"Permission denied ({denied.reason}).")  # fmt: skip
    except WorkflowError as refusal:
        result = _result(tool_name, clock, "refused", refusal.code, str(refusal))
        if tool_name == PROPOSE_TOOL:
            return result  # the workflow already logged proposal_refused
        return _log_and_return(conn, clock, actor, role, tool_name, inputs, result)
    except Exception as error:  # noqa: BLE001 - spec: any other failure becomes internal_error
        # Generic message for the caller; only the error's type name goes into the log.
        result = _result(tool_name, clock, "error", "internal_error",
                         "The tool failed unexpectedly; no answer can be given.")  # fmt: skip
        inputs = dict(inputs, exception_type=type(error).__name__)
        return _log_and_return(conn, clock, actor, role, tool_name, inputs, result)

    # 5 log (a created proposal is already logged by the workflow as proposal_created)
    if tool_name == PROPOSE_TOOL and result.status == "ok":
        return result
    return _log_and_return(conn, clock, actor, role, tool_name, inputs, result)


def run_tool(conn, clock, user_id, tool_name, raw_args, deps) -> ToolResult:
    """Run one tool call for the user given by the CALLER. Never raises."""
    try:
        return _run(conn, clock, user_id, tool_name, raw_args, deps)
    except Exception:  # noqa: BLE001 - last line of defence (for example a broken clock)
        try:
            as_of = audit.clock_text(clock)
        except Exception:  # noqa: BLE001 - even the clock may be broken here
            as_of = "unknown"
        return ToolResult(tool="unknown_tool" if not isinstance(tool_name, str) else tool_name[:64],
                          status="error", as_of=as_of, reason_code="internal_error",
                          message="The tool failed unexpectedly; no answer can be given.")  # fmt: skip
