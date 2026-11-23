"""The types of the tool layer: argument models, the ToolResult, the ToolSpec and the deps.

Every argument model is frozen and forbids unknown fields, so a user_id, role, token or any other
field that the model invents is rejected. The acting user never comes from the arguments.
"""

from dataclasses import dataclass
from datetime import date
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictInt, StringConstraints, model_validator

from opsbrain import config
from opsbrain.ontology.actions import ActionName
from opsbrain.store.policy import ApprovalPolicy

# The seven tools, in catalog order. Nothing else can be called.
TOOL_NAMES = (
    "search_orders",
    "get_order",
    "get_seller_stats",
    "get_risk_score",
    "list_inflight_orders",
    "top_risky_orders",
    "propose_action",
)

DEFAULT_LIMIT = 20  # rows returned when the caller gives no limit
DEFAULT_TOP_N = 10  # orders ranked by top_risky_orders when the caller gives no n

# An id: 1 to 64 letters, digits, underscores or hyphens (no spaces, quotes or semicolons).
Identifier = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{1,64}$")]
# A Brazilian state code: two uppercase letters.
StateCode = Annotated[str, StringConstraints(pattern=r"^[A-Z]{2}$")]
# A row limit from 1 to TOOL_MAX_ROWS. A whole number only (a text "5" or 5.0 is refused).
RowLimit = Annotated[StrictInt, Field(ge=1, le=config.TOOL_MAX_ROWS)]
# Money as decimal text with at most 2 decimals, for example "12.50".
MoneyText = Annotated[str, StringConstraints(pattern=r"^[0-9]+(\.[0-9]{1,2})?$")]
# The reason of a proposal: outer spaces removed, then 1 to 500 characters.
ReasonText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
InFlightStage = Literal["PLACED", "WITH_COURIER"]


class ToolArgs(BaseModel):
    """Base class of all argument models: frozen, and unknown fields are an error."""

    model_config = ConfigDict(frozen=True, extra="forbid")


class SearchOrdersArgs(ToolArgs):
    customer_state: StateCode | None = None
    seller_id: Identifier | None = None
    purchased_on_or_after: date | None = None
    purchased_before: date | None = None
    limit: RowLimit = DEFAULT_LIMIT

    @model_validator(mode="after")
    def _needs_a_filter(self):
        filters = (self.customer_state, self.seller_id, self.purchased_on_or_after,
                   self.purchased_before)  # fmt: skip
        if all(value is None for value in filters):
            raise ValueError("give at least one filter (no whole-table listings)")
        return self


class GetOrderArgs(ToolArgs):
    order_id: Identifier


class GetSellerStatsArgs(ToolArgs):
    seller_id: Identifier


class GetRiskScoreArgs(ToolArgs):
    order_id: Identifier


class ListInflightOrdersArgs(ToolArgs):
    stage: InFlightStage | None = None
    customer_state: StateCode | None = None
    limit: RowLimit = DEFAULT_LIMIT


class TopRiskyOrdersArgs(ToolArgs):
    stage: InFlightStage = "WITH_COURIER"
    n: RowLimit = DEFAULT_TOP_N
    customer_state: StateCode | None = None


class ProposeActionArgs(ToolArgs):
    action_name: ActionName
    order_id: Identifier
    reason: ReasonText
    amount_brl: MoneyText | None = None


# ---------------------------------------------------------------- results


class Source(BaseModel):
    """Where a result came from."""

    model_config = ConfigDict(frozen=True)

    kind: Literal["duckdb_table", "model", "function"]
    name: str
    detail: str


class ToolResult(BaseModel):
    """What every tool call returns. Only JSON-native values.

    status: ok (a real answer; zero rows is fine), cannot_answer (a valid request the data cannot
    answer), refused (permission or business rule), error (bad arguments, unknown tool, no audit
    log, or an unexpected failure). "I cannot answer" is a correct result, never a guess.
    """

    model_config = ConfigDict(frozen=True)

    tool: str
    status: Literal["ok", "cannot_answer", "refused", "error"]
    as_of: str
    data: dict | list | None = None
    sources: list[Source] = []
    row_count: int = 0
    notes: list[str] = []
    reason_code: str | None = None
    message: str | None = None


class ToolSpec(BaseModel):
    """One entry of the tool catalog (handed to the model wrapper in Session 3.4)."""

    model_config = ConfigDict(frozen=True)

    name: str
    description: str
    permission: str
    input_schema: dict[str, Any]


@dataclass(frozen=True)
class ToolDeps:
    """What the tools need besides the app database: the data, the order lookup, the policy."""

    data: Any  # a DataAccess (see data_access.py)
    lookup: Any  # an OrderFactsLookup (see store/order_facts.py)
    policy: ApprovalPolicy


@dataclass(frozen=True)
class ToolContext:
    """One call: the app database, the pretend clock, the acting user (from code) and the deps."""

    conn: Any
    clock: Any
    user_id: str
    deps: ToolDeps
