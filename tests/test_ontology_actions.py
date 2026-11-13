"""The action registry: the full matrix of action x stage x role, and the input rules."""

from decimal import Decimal
from itertools import product

import pytest
from pydantic import ValidationError

from opsbrain.ontology.actions import (
    ACTIONS,
    ActionName,
    Role,
    RoleNotAllowedError,
    StageNotAllowedError,
    UnknownActionError,
    cannot_self_approve,
    validate_action_request,
)
from opsbrain.ontology.stages import OrderStage

# The rules, written out by hand here (business rules 6.5), independent of the registry.
STAGES_FOR = {
    ActionName.flag_order_for_review: {OrderStage.PLACED},
    ActionName.nudge_seller: {OrderStage.PLACED},
    ActionName.warn_customer: {OrderStage.WITH_COURIER},
    ActionName.offer_compensation: {OrderStage.WITH_COURIER},
}
ROLES_ALLOWED = {Role.ops_manager, Role.admin}


def good_params(action):
    params = {"order_id": "o1", "reason": "slow seller"}
    if action == ActionName.offer_compensation:
        params["amount_brl"] = Decimal("10.50")
    return params


def test_exactly_four_actions_and_three_roles():
    assert {a.value for a in ActionName} == {
        "flag_order_for_review", "nudge_seller", "warn_customer", "offer_compensation",
    }  # fmt: skip
    assert {r.value for r in Role} == {"analyst", "ops_manager", "admin"}
    assert set(ACTIONS) == set(ActionName)
    assert cannot_self_approve is True


@pytest.mark.parametrize(
    "action,stage,role", list(product(ActionName, OrderStage, Role)), ids=lambda x: x.value
)
def test_full_matrix(action, stage, role):
    stage_ok = stage in STAGES_FOR[action]
    role_ok = role in ROLES_ALLOWED
    params = good_params(action)
    if stage_ok and role_ok:
        request = validate_action_request(action, params, stage, role)
        assert request.action == action and request.stage == stage
        assert request.proposer_role == role
    elif not stage_ok:
        with pytest.raises(StageNotAllowedError):
            validate_action_request(action, params, stage, role)
    else:
        with pytest.raises(RoleNotAllowedError):
            validate_action_request(action, params, stage, role)


def test_no_action_is_allowed_outside_placed_and_with_courier():
    for action in ActionName:
        for stage in (OrderStage.NOT_YET_PLACED, OrderStage.DELIVERED, OrderStage.CANCELED):
            assert stage not in ACTIONS[action].allowed_stages


def test_analyst_has_neither_proposer_nor_approver_rights():
    for spec in ACTIONS.values():
        assert Role.analyst not in spec.allowed_proposer_roles
        assert Role.analyst not in spec.allowed_approver_roles


def test_unknown_action_name():
    with pytest.raises(UnknownActionError):
        validate_action_request("delete_everything", {}, OrderStage.PLACED, Role.admin)
    with pytest.raises(UnknownActionError):
        validate_action_request(None, {}, OrderStage.PLACED, Role.admin)


def test_action_name_can_be_given_as_text():
    request = validate_action_request(
        "nudge_seller", good_params(ActionName.nudge_seller), OrderStage.PLACED, Role.admin
    )
    assert request.action == ActionName.nudge_seller


PLACED = OrderStage.PLACED
FLAG = ActionName.flag_order_for_review


@pytest.mark.parametrize(
    "params",
    [
        {"order_id": "o1"},  # reason missing
        {"order_id": "o1", "reason": ""},
        {"order_id": "o1", "reason": "   "},
        {"order_id": "o1", "reason": "x" * 501},
        {"reason": "ok"},  # order id missing
        {"order_id": "", "reason": "ok"},
        {"order_id": "o1", "reason": "ok", "amount_brl": "5.00"},  # extra field
        {"order_id": "o1", "reason": "ok", "surprise": 1},
    ],
)
def test_bad_inputs_are_rejected(params):
    with pytest.raises(ValidationError):
        validate_action_request(FLAG, params, PLACED, Role.ops_manager)


def test_reason_of_exactly_500_characters_is_accepted():
    request = validate_action_request(
        FLAG, {"order_id": "o1", "reason": "x" * 500}, PLACED, Role.ops_manager
    )
    assert len(request.inputs.reason) == 500


COMPENSATE = ActionName.offer_compensation
COURIER = OrderStage.WITH_COURIER


@pytest.mark.parametrize("amount", [None, 0, "0", "0.00", -1, "-5.00", "1.005", "10.123"])
def test_compensation_amount_rules_reject(amount):
    params = {"order_id": "o1", "reason": "late"}
    if amount is not None:
        params["amount_brl"] = amount
    with pytest.raises(ValidationError):
        validate_action_request(COMPENSATE, params, COURIER, Role.admin)


@pytest.mark.parametrize("amount", ["0.01", "5", "10.50", Decimal("99.99")])
def test_compensation_amount_rules_accept(amount):
    params = {"order_id": "o1", "reason": "late", "amount_brl": amount}
    request = validate_action_request(COMPENSATE, params, COURIER, Role.admin)
    assert request.inputs.amount_brl == Decimal(str(amount))


def test_validate_only_validates_and_returns_a_frozen_request():
    request = validate_action_request(FLAG, good_params(FLAG), PLACED, Role.admin)
    with pytest.raises(ValidationError):
        request.stage = OrderStage.DELIVERED
