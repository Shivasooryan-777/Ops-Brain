"""The typed action registry: which action is allowed at which stage, and for which role.

This file only VALIDATES a request. It never executes an action and never writes anything.
Open items for Phase 3 (see docs/decisions.md): the amount input and a compensation cap.
A compensation cap check is NOT done here.
"""

from decimal import Decimal
from enum import Enum
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from opsbrain.ontology.stages import OrderStage


class ActionName(str, Enum):
    flag_order_for_review = "flag_order_for_review"
    nudge_seller = "nudge_seller"
    warn_customer = "warn_customer"
    offer_compensation = "offer_compensation"


class Role(str, Enum):
    analyst = "analyst"
    ops_manager = "ops_manager"
    admin = "admin"


# ---------------------------------------------------------------- errors


class ActionError(Exception):
    """Base class of the typed errors raised by validate_action_request."""


class UnknownActionError(ActionError):
    """The action name is not in the registry."""


class StageNotAllowedError(ActionError):
    """The action is not allowed at this order stage (business rule 6.5)."""


class RoleNotAllowedError(ActionError):
    """This role may not propose the action."""


# ---------------------------------------------------------------- inputs

# Text with outer spaces removed, at least 1 character.
NonEmptyText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]


class ActionInput(BaseModel):
    """Every action needs the order id and a reason. Unknown extra fields are rejected."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    order_id: NonEmptyText
    reason: Reason


class CompensationInput(ActionInput):
    amount_brl: Decimal = Field(gt=0, decimal_places=2)


# ---------------------------------------------------------------- the registry


class ActionSpec(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: ActionName
    description: str
    allowed_stages: frozenset[OrderStage]
    allowed_proposer_roles: frozenset[Role]
    allowed_approver_roles: frozenset[Role]
    effect: str  # what the action records (nothing is executed in this session)
    input_model: type[ActionInput]


class ValidatedActionRequest(BaseModel):
    """The result of a successful validation. Still only a request: nothing has happened."""

    model_config = ConfigDict(frozen=True)

    action: ActionName
    stage: OrderStage
    proposer_role: Role
    inputs: ActionInput


MANAGER_ROLES = frozenset({Role.ops_manager, Role.admin})  # the analyst has neither right

# Declared now, enforced in Phase 3: nobody may approve their own request.
cannot_self_approve = True

ACTIONS = {
    spec.name: spec
    for spec in [
        ActionSpec(
            name=ActionName.flag_order_for_review,
            description="Put the order on the human review list.",
            allowed_stages=frozenset({OrderStage.PLACED}),
            allowed_proposer_roles=MANAGER_ROLES,
            allowed_approver_roles=MANAGER_ROLES,
            effect="Records that the order was flagged for review, with the reason.",
            input_model=ActionInput,
        ),
        ActionSpec(
            name=ActionName.nudge_seller,
            description="Ask the seller to ship the order quickly.",
            allowed_stages=frozenset({OrderStage.PLACED}),
            allowed_proposer_roles=MANAGER_ROLES,
            allowed_approver_roles=MANAGER_ROLES,
            effect="Records a nudge to the seller of the order, with the reason.",
            input_model=ActionInput,
        ),
        ActionSpec(
            name=ActionName.warn_customer,
            description="Tell the customer that the order may arrive late.",
            allowed_stages=frozenset({OrderStage.WITH_COURIER}),
            allowed_proposer_roles=MANAGER_ROLES,
            allowed_approver_roles=MANAGER_ROLES,
            effect="Records a late-delivery warning to the customer, with the reason.",
            input_model=ActionInput,
        ),
        ActionSpec(
            name=ActionName.offer_compensation,
            description="Offer the customer compensation in BRL.",
            allowed_stages=frozenset({OrderStage.WITH_COURIER}),
            allowed_proposer_roles=MANAGER_ROLES,
            allowed_approver_roles=MANAGER_ROLES,
            effect="Records a compensation offer (amount in BRL) for the order, with the reason.",
            input_model=CompensationInput,
        ),
    ]
}


def validate_action_request(action_name, params: dict, stage: OrderStage, role: Role):
    """Check a request. Returns a ValidatedActionRequest or raises a typed error.

    Checks run in this order: action name, stage, role, then the inputs
    (a pydantic ValidationError for bad inputs). Nothing is executed or written.
    """
    try:
        name = ActionName(action_name)
    except ValueError:
        raise UnknownActionError(f"Unknown action: {action_name!r}") from None
    spec = ACTIONS[name]
    if stage not in spec.allowed_stages:
        raise StageNotAllowedError(f"{name.value} is not allowed at stage {stage.value}")
    if role not in spec.allowed_proposer_roles:
        raise RoleNotAllowedError(f"Role {role.value} may not propose {name.value}")
    inputs = spec.input_model.model_validate(params)
    return ValidatedActionRequest(action=name, stage=stage, proposer_role=role, inputs=inputs)
