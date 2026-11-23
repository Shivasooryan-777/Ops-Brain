"""The approval policy file and the compensation cap rule."""

from decimal import ROUND_DOWN, Decimal

import pytest
from pydantic import ValidationError

from opsbrain import config
from opsbrain.store.policy import (
    ApprovalPolicy,
    check_compensation_amount,
    compensation_cap,
    load_policy,
    money_text,
)
from opsbrain.store.workflow_errors import CompensationCapError

GOOD = {
    "proposal_ttl_hours": 24,
    "compensation_cap_brl": "50.00",
    "compensation_fraction_of_order_value": "0.25",
}


# 1
def test_committed_policy_loads_with_the_declared_final_values():
    policy = load_policy()
    assert config.APPROVAL_POLICY_PATH.is_file()
    assert policy.proposal_ttl_hours == 24
    assert policy.compensation_cap_brl == Decimal("50.00")
    assert policy.compensation_fraction_of_order_value == Decimal("0.25")
    assert isinstance(policy.compensation_cap_brl, Decimal)
    assert isinstance(policy.compensation_fraction_of_order_value, Decimal)


@pytest.mark.parametrize("key, bad", [
    ("proposal_ttl_hours", 0), ("proposal_ttl_hours", 721), ("proposal_ttl_hours", -5),
    ("proposal_ttl_hours", 24.0), ("proposal_ttl_hours", "24"), ("proposal_ttl_hours", True),
    ("compensation_cap_brl", "0"), ("compensation_cap_brl", "0.00"),
    ("compensation_cap_brl", 50.0), ("compensation_cap_brl", "50.0.0"),
    ("compensation_cap_brl", "1e2"), ("compensation_cap_brl", "NaN"),
    ("compensation_cap_brl", "-5.00"), ("compensation_cap_brl", "50.001"),
    ("compensation_cap_brl", " 50.00"),
    ("compensation_fraction_of_order_value", "0"), ("compensation_fraction_of_order_value", "1.01"),
    ("compensation_fraction_of_order_value", 0.25), ("compensation_fraction_of_order_value", "abc"),
    ("compensation_fraction_of_order_value", "Infinity"),
])  # fmt: skip
def test_bad_values_are_rejected(key, bad):
    with pytest.raises(ValidationError):
        ApprovalPolicy(**dict(GOOD, **{key: bad}))


def test_edges_that_are_allowed_and_unknown_keys(tmp_path):
    assert ApprovalPolicy(**dict(GOOD, proposal_ttl_hours=1)).proposal_ttl_hours == 1
    assert ApprovalPolicy(**dict(GOOD, proposal_ttl_hours=720)).proposal_ttl_hours == 720
    one = ApprovalPolicy(**dict(GOOD, compensation_fraction_of_order_value="1"))
    assert one.compensation_fraction_of_order_value == Decimal(1)
    with pytest.raises(ValidationError):
        ApprovalPolicy(**dict(GOOD, extra_key=1))
    file = tmp_path / "bad.toml"
    file.write_text("proposal_ttl_hours = 24\ncompensation_cap_brl = 50.0\n"
                    'compensation_fraction_of_order_value = "0.25"\n', encoding="utf-8")  # fmt: skip
    with pytest.raises(ValidationError):
        load_policy(file)


# 2
def my_cap(value, cap, fraction):
    """The test's own version of the rule: the smaller of cap and value x fraction (cents down)."""
    share = (value * fraction).quantize(Decimal("0.01"), rounding=ROUND_DOWN)
    return min(share, cap)


CAP_CASES = [
    # (order value, absolute cap, fraction)
    ("100.00", "50.00", "0.25"),  # the share is smaller
    ("400.00", "50.00", "0.25"),  # equal
    ("1000.00", "50.00", "0.25"),  # the absolute cap is smaller
    ("33.33", "50.00", "0.25"),  # 8.3325 is rounded DOWN
    ("10.03", "50.00", "0.33"),  # 3.3099 is rounded DOWN
    ("0.03", "50.00", "0.25"),  # rounds down to 0.00
    ("99.99", "25.00", "1"),
]


@pytest.mark.parametrize("value, cap, fraction", CAP_CASES)
def test_cap_rule_table(value, cap, fraction):
    policy = ApprovalPolicy(**dict(GOOD, compensation_cap_brl=cap,
                                   compensation_fraction_of_order_value=fraction))  # fmt: skip
    expected = my_cap(Decimal(value), Decimal(cap), Decimal(fraction))
    assert compensation_cap(Decimal(value), policy) == expected
    # the cap itself passes, one cent above is refused
    assert check_compensation_amount(expected, Decimal(value), policy) == expected
    with pytest.raises(CompensationCapError) as refused:
        check_compensation_amount(expected + Decimal("0.01"), Decimal(value), policy)
    assert refused.value.code == "compensation_cap_exceeded"


@pytest.mark.parametrize("value", [None, Decimal(0), Decimal("0.00"), Decimal("-1.00")])
def test_unknown_or_zero_value_gives_order_value_unknown(value):
    policy = ApprovalPolicy(**GOOD)
    with pytest.raises(CompensationCapError) as refused:
        compensation_cap(value, policy)
    assert refused.value.code == "order_value_unknown"
    with pytest.raises(CompensationCapError) as refused:
        check_compensation_amount(Decimal("1.00"), value, policy)
    assert refused.value.code == "order_value_unknown"


def test_money_text_has_exactly_two_decimals():
    assert money_text(Decimal(10)) == "10.00"
    assert money_text(Decimal("10.5")) == "10.50"
    assert money_text("7.25") == "7.25"
