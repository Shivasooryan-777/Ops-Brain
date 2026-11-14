"""Cost settings (read from configs/ops_costs.toml) and the data-derived cost of a missed late order.

No cost number is written in this file: they all come from the config file.
The missed-late cost is DERIVED from review scores (silver only), never typed.
"""

import tomllib
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from pydantic import BaseModel, ConfigDict, field_validator, model_validator

from opsbrain import config


class CostConfig(BaseModel):
    """The cost settings. Unknown keys are an error, and every number must be positive."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    false_alarm_cost: float
    unhappy_customer_cost: float
    unhappy_score_max: int
    rescue_rate: float
    rescue_rates_shown: list[float]
    sensitivity_multipliers: list[float]
    capacity_n_values: list[int]
    capacity_n_default: int

    @field_validator("false_alarm_cost", "unhappy_customer_cost", "rescue_rate")
    @classmethod
    def _positive_number(cls, value):
        if not value > 0:
            raise ValueError("must be positive")
        return value

    @field_validator("unhappy_score_max", "capacity_n_default")
    @classmethod
    def _positive_int(cls, value):
        if value <= 0:
            raise ValueError("must be positive")
        return value

    @field_validator("rescue_rates_shown", "sensitivity_multipliers", "capacity_n_values")
    @classmethod
    def _positive_list(cls, values):
        if len(values) == 0 or any(not v > 0 for v in values):
            raise ValueError("must be a non-empty list of positive numbers")
        return values

    @model_validator(mode="after")
    def _rates_are_shares(self):
        # A rescue rate is a share of the cost: it cannot be above 1.
        if self.rescue_rate > 1 or any(r > 1 for r in self.rescue_rates_shown):
            raise ValueError("rescue rates are shares and cannot be above 1")
        if self.capacity_n_default not in self.capacity_n_values:
            raise ValueError("capacity_n_default must be one of capacity_n_values")
        return self


def load_costs(path=None) -> CostConfig:
    """Read and check the cost file (default: configs/ops_costs.toml)."""
    file = Path(path) if path is not None else config.COSTS_CONFIG_PATH
    with open(file, "rb") as handle:
        values = tomllib.load(handle)
    return CostConfig(**values)


def threshold_pstar(false_alarm_cost: float, missed_late_cost: float) -> float:
    """The cost-optimal threshold for calibrated probabilities: fa / (fa + missed).

    Flagging an order with late probability p costs (1 - p) x fa in expectation; not flagging it
    costs p x missed. Flag when (1 - p) x fa <= p x missed, that is p >= fa / (fa + missed).
    """
    return false_alarm_cost / (false_alarm_cost + missed_late_cost)


# ---------------------------------------------------------------- the missed-late cost from data


class NonPositiveDeltaError(Exception):
    """Late orders were not less happy than on-time orders: the cost cannot be derived."""


@dataclass(frozen=True)
class Grounding:
    """Everything computed for the cost grounding table."""

    n_labeled_before_cut: int
    n_without_review: int
    n_late: int
    n_on_time: int
    unhappy_share_late: float
    unhappy_share_on_time: float
    mean_score_late: float
    mean_score_on_time: float
    delta: float
    missed_late_cost: float
    cost_ratio: float


# One review per order: the latest review_creation_date; ties: latest review_answer_timestamp,
# then smallest review_id. Orders without a review get NULL and are left out later.
ONE_REVIEW_SQL = """
WITH ranked AS (
    SELECT order_id, review_score,
           ROW_NUMBER() OVER (
               PARTITION BY order_id
               ORDER BY review_creation_date DESC NULLS LAST,
                        review_answer_timestamp DESC NULLS LAST,
                        review_id ASC
           ) AS rn
    FROM order_reviews
),
chosen AS (SELECT order_id, review_score FROM ranked WHERE rn = 1)
SELECT l.order_id, l.is_late, c.review_score
FROM order_label l
JOIN orders o ON o.order_id = l.order_id
LEFT JOIN chosen c ON c.order_id = l.order_id
WHERE l.label_status = 'LABELED' AND o.order_delivered_customer_date < ?
"""


def derive_grounding(con, costs: CostConfig, train_cut: datetime | None = None) -> Grounding:
    """Derive the missed-late cost from the data. `con` is a connection to the silver database.

    Uses LABELED orders delivered strictly before the train cut, one review each (the rule above),
    and leaves out orders without a review. delta = P(unhappy | late) - P(unhappy | on time);
    missed_late_cost = delta x unhappy_customer_cost. This is an ASSOCIATION, not proof that
    lateness caused the low score. Raises NonPositiveDeltaError if delta is not positive.
    """
    cut = train_cut or config.TRAIN_CUT
    rows = con.execute(ONE_REVIEW_SQL, [cut]).fetchall()
    reviewed = [(bool(late), int(score)) for _, late, score in rows if score is not None]
    late = [score for is_late, score in reviewed if is_late]
    on_time = [score for is_late, score in reviewed if not is_late]
    if not late or not on_time:
        raise NonPositiveDeltaError("need late and on-time orders with a review")
    unhappy = lambda scores: sum(1 for s in scores if s <= costs.unhappy_score_max) / len(scores)
    share_late, share_on_time = unhappy(late), unhappy(on_time)
    delta = share_late - share_on_time
    if not delta > 0:
        raise NonPositiveDeltaError(f"delta is {delta}: late orders are not less happy")
    missed = delta * costs.unhappy_customer_cost
    return Grounding(
        n_labeled_before_cut=len(rows),
        n_without_review=len(rows) - len(reviewed),
        n_late=len(late),
        n_on_time=len(on_time),
        unhappy_share_late=share_late,
        unhappy_share_on_time=share_on_time,
        mean_score_late=sum(late) / len(late),
        mean_score_on_time=sum(on_time) / len(on_time),
        delta=delta,
        missed_late_cost=missed,
        cost_ratio=missed / costs.false_alarm_cost,
    )
