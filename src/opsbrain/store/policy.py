"""The approval policy (read from configs/approval_policy.toml) and the compensation cap rule.

Loaded and checked the same way as model/costs.py loads its TOML file. No policy number is
written in this file: they all come from the config file. Functions take an ApprovalPolicy
argument; only scripts load the file.
"""

import re
import tomllib
from decimal import ROUND_DOWN, Decimal
from pathlib import Path

from pydantic import BaseModel, ConfigDict, field_validator

from opsbrain import config
from opsbrain.store.workflow_errors import CompensationCapError

CENT = Decimal("0.01")

# Plain decimal text only: digits, then optionally a point and more digits (no sign, no
# exponent, no spaces, no "NaN"). Money may have at most 2 decimals.
_MONEY_TEXT = r"^[0-9]+(\.[0-9]{1,2})?$"
_DECIMAL_TEXT = r"^[0-9]+(\.[0-9]+)?$"


def _decimal_from_text(value, pattern: str, name: str) -> Decimal:
    """Turn TOML text into a Decimal. Numbers (floats or ints) are refused on purpose."""
    if not isinstance(value, str) or re.fullmatch(pattern, value) is None:
        raise ValueError(f'{name} must be decimal TEXT such as "50.00", got {value!r}')
    return Decimal(value)


class ApprovalPolicy(BaseModel):
    """The approval settings. Unknown keys are an error."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    proposal_ttl_hours: int
    compensation_cap_brl: Decimal
    compensation_fraction_of_order_value: Decimal

    @field_validator("proposal_ttl_hours", mode="before")
    @classmethod
    def _ttl_in_range(cls, value):
        # bool is a kind of int in Python, so it is refused explicitly.
        if isinstance(value, bool) or not isinstance(value, int):
            # ValueError (not TypeError) so that pydantic reports it as a validation error.
            raise ValueError("proposal_ttl_hours must be a whole number")  # noqa: TRY004
        if not 1 <= value <= 720:
            raise ValueError("proposal_ttl_hours must be between 1 and 720")
        return value

    @field_validator("compensation_cap_brl", mode="before")
    @classmethod
    def _cap_positive(cls, value):
        cap = _decimal_from_text(value, _MONEY_TEXT, "compensation_cap_brl")
        if not cap > 0:
            raise ValueError("compensation_cap_brl must be greater than 0")
        return cap

    @field_validator("compensation_fraction_of_order_value", mode="before")
    @classmethod
    def _fraction_share(cls, value):
        fraction = _decimal_from_text(value, _DECIMAL_TEXT, "compensation_fraction_of_order_value")
        if not (fraction > 0 and fraction <= 1):
            raise ValueError("compensation_fraction_of_order_value must be > 0 and at most 1")
        return fraction


def load_policy(path=None) -> ApprovalPolicy:
    """Read and check the policy file (default: configs/approval_policy.toml)."""
    file = Path(path) if path is not None else config.APPROVAL_POLICY_PATH
    with open(file, "rb") as handle:
        values = tomllib.load(handle)
    return ApprovalPolicy(**values)


# ---------------------------------------------------------------- the compensation cap


def compensation_cap(order_value_brl, policy: ApprovalPolicy) -> Decimal:
    """The cap for one order: the SMALLER of the absolute cap and (value x fraction), the latter
    rounded DOWN to cents. An unknown or non-positive order value means no compensation at all."""
    if order_value_brl is None or not order_value_brl > 0:
        raise CompensationCapError(
            "The order value is unknown or not above 0: compensation cannot be offered.",
            code="order_value_unknown",
        )
    share = (Decimal(order_value_brl) * policy.compensation_fraction_of_order_value).quantize(
        CENT, rounding=ROUND_DOWN
    )
    return min(policy.compensation_cap_brl, share)


def money_text(amount) -> str:
    """Money as text with exactly 2 decimals, for example "12.50" (how money is stored)."""
    return str(Decimal(amount).quantize(CENT))


def check_compensation_amount(amount_brl, order_value_brl, policy: ApprovalPolicy) -> Decimal:
    """Raise if the amount is above the cap (equal to the cap is allowed). Returns the cap."""
    cap = compensation_cap(order_value_brl, policy)
    if Decimal(amount_brl) > cap:
        raise CompensationCapError(
            f"Amount {amount_brl} BRL is above the cap of {cap} BRL for this order.",
            code="compensation_cap_exceeded",
        )
    return cap
