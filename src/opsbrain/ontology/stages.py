"""Order stages, decided from the pretend clock only (never the real date)."""

from enum import Enum

from opsbrain.clock import PretendClock
from opsbrain.ontology.objects import Order, Shipment

# Final statuses that mean "this order will not be delivered".
CANCELED_STATUSES = ("canceled", "unavailable")


class OrderStage(str, Enum):
    NOT_YET_PLACED = "NOT_YET_PLACED"
    PLACED = "PLACED"  # checkpoint A
    WITH_COURIER = "WITH_COURIER"  # checkpoint B
    DELIVERED = "DELIVERED"
    CANCELED = "CANCELED"


def stage_of(order: Order, shipment: Shipment | None, clock: PretendClock) -> OrderStage:
    """The stage of an order at the clock's now. The first matching rule wins.

    A purchase after now comes FIRST: an order that was not placed yet has no status to look at
    (looking at its final status would use future information).

    Limit: Olist has no cancellation timestamp, so CANCELED uses the FINAL status, for orders
    purchased on or before now.
    """
    if order.purchase_ts > clock.now():
        return OrderStage.NOT_YET_PLACED
    if order.status in CANCELED_STATUSES:
        return OrderStage.CANCELED
    if shipment is not None:
        if clock.has_happened(shipment.delivered_ts):
            return OrderStage.DELIVERED
        if shipment.carrier_ts_valid and clock.has_happened(shipment.carrier_ts):
            return OrderStage.WITH_COURIER
    return OrderStage.PLACED
