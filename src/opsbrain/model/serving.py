"""Score ONE order with the v2 model of record and explain the score.

Reads only the order's row in the feature table (olist_features.duckdb, READ-ONLY). It never
touches the outcome of an order and never reads the stored predictions, so the answer is computed
from the facts known at the checkpoint and nothing else.

Explanation = LightGBM per-order contributions (pred_contrib). They are in raw log-odds and,
together with the expected value, add up to the raw score. The calibrated log-odds are
intercept + slope x raw score, so each contribution is multiplied by the static Platt slope and
the Platt intercept goes to the base value. A contribution is not a cause.
"""

from dataclasses import dataclass, field

import numpy as np

from opsbrain import config
from opsbrain.model import artifacts
from opsbrain.model.calibrate import apply_platt, sigmoid
from opsbrain.model.train import build_model_matrix
from opsbrain.store.db import get_connection

VARIANT = "v2"  # the model of record
TOP_FEATURES = 5
ADD_UP_TOLERANCE = 1e-6  # contributions plus base value must equal the raw score within this
CHECKPOINTS = ("A", "B")

# Units shown next to numbers where they are obvious.
UNITS = {
    "promised_days": "days",
    "handover_delay_days": "days",
    "remaining_days_to_promise": "days",
    "handover_vs_limit_days": "days",
    "seller_prior_mean_delay_days": "days",
    "approval_delay_hours": "hours",
    "distance_km": "km",
    "total_weight_g": "grams",
    "total_volume_cm3": "cm3",
    "total_price": "BRL",
    "total_freight": "BRL",
}
NOT_CAUSE = "contribution is not cause"


# ---------------------------------------------------------------- errors


class ServingError(Exception):
    """Base class of the typed errors of this module."""


class OrderNotScoredError(ServingError):
    """The order has no row in the feature table of this checkpoint (it cannot be scored)."""

    def __init__(self, order_id: str, checkpoint: str, reason_code: str | None):
        self.order_id = order_id
        self.checkpoint = checkpoint
        self.reason_code = reason_code
        if reason_code:
            why = f"it was excluded from checkpoint {checkpoint} (reason: {reason_code})"
        else:
            why = (
                f"it is not in the checkpoint {checkpoint} feature table and has no recorded reason"
            )
        super().__init__(f"Order {order_id!r} cannot be scored: {why}.")


class AdditivityError(ServingError):
    """The contributions did not add up to the raw score (this should never happen)."""


# ---------------------------------------------------------------- the result


@dataclass
class ScoreResult:
    order_id: str
    checkpoint: str
    raw_score: float  # raw log-odds
    p_raw: float
    p_static: float  # the calibrated probability of a late delivery
    base_value_raw: float  # expected value of the model, raw log-odds
    base_value_calibrated: float  # Platt intercept + slope x base value
    top_features: list = field(default_factory=list)
    summary: str = ""
    inputs: dict = field(default_factory=dict)  # the feature values that were scored
    all_contributions_raw: dict = field(default_factory=dict)

    def as_text(self) -> str:
        """A readable text version (used by scripts/explain_order.py)."""
        lines = [
            f"Order {self.order_id} at checkpoint {self.checkpoint} (model {VARIANT})",
            f"  raw model score (log-odds): {self.raw_score:+.4f}  raw probability {self.p_raw:.4f}",
            f"  calibrated probability of a late delivery: {self.p_static:.4f}",
            f"  base value, calibrated log-odds: {self.base_value_calibrated:+.4f}",
            "  Top features (contribution in CALIBRATED log-odds = Platt slope x raw contribution;",
            "  the Platt intercept is part of the base value):",
        ]
        for i, f in enumerate(self.top_features, start=1):
            lines.append(
                f"    {i}. {f['feature']} = {f['value']}  ->  {f['contribution']:+.4f}  "
                f"({f['direction']})"
            )
        lines += ["", self.summary, f"Note: {NOT_CAUSE}."]
        return "\n".join(lines)


# ---------------------------------------------------------------- loading (cached)

_CACHE: dict = {}


def clear_cache() -> None:
    """Forget the loaded models (used by the benchmark to measure a cold start)."""
    _CACHE.clear()


def _artifacts(checkpoint: str) -> artifacts.Artifacts:
    if checkpoint not in CHECKPOINTS:
        raise ValueError(f"Unknown checkpoint: {checkpoint!r} (use 'A' or 'B')")
    if checkpoint not in _CACHE:
        _CACHE[checkpoint] = artifacts.load_artifacts(checkpoint, variant=VARIANT)
    return _CACHE[checkpoint]


def read_feature_row(order_id: str, checkpoint: str):
    """The order's feature values (one row, the model's feature columns only), READ-ONLY.

    Raises OrderNotScoredError, with the exclusion reason if there is one, when the order has no
    row in the checkpoint's feature table.
    """
    features = _artifacts(checkpoint).card["features"]
    columns = ", ".join(features)
    con = get_connection(config.OLIST_FEATURES_DB, read_only=True)
    try:
        row = con.execute(
            f"SELECT {columns} FROM features_{checkpoint} WHERE order_id = ?", [order_id]
        ).df()
        if len(row) == 0:
            found = con.execute(
                "SELECT reason_code FROM feature_exclusions WHERE checkpoint = ? AND order_id = ?",
                [checkpoint, order_id],
            ).fetchone()
            raise OrderNotScoredError(order_id, checkpoint, found[0] if found else None)
    finally:
        con.close()
    return row


# ---------------------------------------------------------------- showing values


def format_value(feature: str, value) -> str:
    """The order's actual value as text, with units where obvious."""
    if value is None or (isinstance(value, float) and np.isnan(value)):
        return "missing"
    if isinstance(value, (bool, np.bool_)):
        return "yes" if value else "no"
    if isinstance(value, str):
        return value
    number = float(value)
    text = f"{int(number)}" if number == int(number) else f"{number:.3f}".rstrip("0")
    unit = UNITS.get(feature)
    return f"{text} {unit}" if unit else text


def _direction(contribution: float) -> str:
    if contribution > 0:
        return "raises risk"
    if contribution < 0:
        return "lowers risk"
    return "no effect on risk"


def build_summary(result: "ScoreResult") -> str:
    """One sentence built ONLY from the fields of the result."""
    first, second = result.top_features[0], result.top_features[1]
    return (
        f"At checkpoint {result.checkpoint} the calibrated chance that order {result.order_id} "
        f"is late is {result.p_static:.1%}; the largest contribution is {first['feature']} = "
        f"{first['value']} ({first['direction']}, {first['contribution']:+.3f} calibrated "
        f"log-odds), then {second['feature']} = {second['value']} ({second['direction']}, "
        f"{second['contribution']:+.3f}); {NOT_CAUSE}."
    )


# ---------------------------------------------------------------- scoring and explaining


def score_order(order_id: str, checkpoint: str) -> ScoreResult:
    """Score one order at checkpoint 'A' or 'B' and explain the score."""
    art = _artifacts(checkpoint)
    features = art.card["features"]
    row = read_feature_row(order_id, checkpoint)
    matrix = build_model_matrix(row[features], checkpoint, art.card["category_maps"], VARIANT)

    raw = float(np.asarray(art.booster.predict(matrix, raw_score=True))[0])
    contrib = np.asarray(art.booster.predict(matrix, pred_contrib=True))[0]
    names = art.booster.feature_name()
    base_raw = float(contrib[-1])
    if abs(float(contrib.sum()) - raw) > ADD_UP_TOLERANCE:
        raise AdditivityError(f"contributions sum to {contrib.sum()} but the raw score is {raw}")

    platt = art.platt
    calibrated = platt.slope * contrib[:-1]  # calibrated log-odds contributions
    order = sorted(range(len(names)), key=lambda i: (-abs(calibrated[i]), names[i]))
    top = [
        {
            "feature": names[i],
            "value": format_value(names[i], row[names[i]].iloc[0]),
            "contribution": float(calibrated[i]),
            "direction": _direction(float(calibrated[i])),
        }
        for i in order[:TOP_FEATURES]
    ]
    result = ScoreResult(
        order_id=order_id,
        checkpoint=checkpoint,
        raw_score=raw,
        p_raw=float(sigmoid(raw)),
        p_static=float(apply_platt(raw, platt)),
        base_value_raw=base_raw,
        base_value_calibrated=float(platt.intercept + platt.slope * base_raw),
        top_features=top,
        inputs={name: row[name].iloc[0] for name in features},
        all_contributions_raw={n: float(c) for n, c in zip(names, contrib[:-1], strict=True)},
    )
    result.summary = build_summary(result)
    return result
