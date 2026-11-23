"""As-of discipline: a tool may only show what was KNOWN at the pretend now (rules 6.2 and 6.4).

order_view is the ONE function that turns raw order facts into what a tool may show:
- an order purchased after now is treated as not existing (OrderNotPlacedYetError);
- any time later than now is dropped (the hand-over time is shown only once it has happened);
- the delivered time, the final status, the late flag and review data are never shown;
- the customer's location is the two-letter state only (no ids, no zip codes, no payments).
The only value allowed to lie in the future is the promised delivery date (a promise known at
purchase): FUTURE_OK_FIELDS.
"""

from datetime import date, datetime

from opsbrain.ontology.stages import stage_of
from opsbrain.store.policy import money_text

FUTURE_OK_FIELDS = frozenset({"promised_delivery_date"})


class OrderNotPlacedYetError(Exception):
    """The order is purchased after the pretend now, so for the tools it does not exist yet."""


def known_at_now(moment, clock):
    """The moment if it has happened by the pretend now, else None."""
    return moment if clock.has_happened(moment) else None


def _later_than_now(value, clock) -> bool:
    """True for a date or time that lies after the pretend now."""
    now = clock.now()
    if isinstance(value, datetime):
        return value > now
    if isinstance(value, date):
        return value > now.date()
    return False


def mask_future(view: dict, clock) -> dict:
    """A copy of the view where every date or time later than now is None (except the allowed)."""
    return {
        key: None if key not in FUTURE_OK_FIELDS and _later_than_now(value, clock) else value
        for key, value in view.items()
    }


def _as_text(value):
    """Dates and times as ISO text (seconds precision); everything else unchanged."""
    if isinstance(value, datetime):
        return value.isoformat(timespec="seconds")
    if isinstance(value, date):
        return value.isoformat()
    return value


def order_view(record, clock, detail: bool = False) -> dict:
    """What a tool may show about one order at the pretend now.

    detail=False: the summary (id, stage, purchase time, promised date, customer state).
    detail=True: also the hand-over time (if it has happened), sellers, item count, order value
    and days until the promised date.
    """
    order, shipment = record.order, record.shipment
    if order.purchase_ts > clock.now():
        raise OrderNotPlacedYetError("The order is not placed yet at the pretend now.")
    promised = order.estimated_delivery_ts.date() if order.estimated_delivery_ts else None
    view = {
        "order_id": order.order_id,
        "stage": stage_of(order, shipment, clock).value,
        "purchase_time": order.purchase_ts,
        "promised_delivery_date": promised,
        "customer_state": record.customer_state,
    }
    if detail:
        handover = None
        if shipment is not None and shipment.carrier_ts_valid:
            handover = known_at_now(shipment.carrier_ts, clock)
        value = record.order_value_brl
        view["handover_time"] = handover
        view["seller_ids"] = list(record.seller_ids)
        view["item_count"] = record.item_count
        view["order_value_brl"] = money_text(value) if value is not None else None
        view["days_until_promised"] = (
            (promised - clock.now().date()).days if promised is not None else None
        )
    masked = mask_future(view, clock)  # a second safety net: nothing later than now slips out
    return {key: _as_text(value) for key, value in masked.items()}
