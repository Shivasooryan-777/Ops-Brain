"""The return-risk PROXY label on an Order (Curveball 2). A proxy for return risk, not a return.

Olist has no returns field. return_risk_proxy marks an order whose payment was approved but
which ended canceled or unavailable: the order failed after the money was confirmed.

It is a LABEL (an outcome), never an input to a decision about an order that is still in
flight. It uses only the pretend clock (a bound parameter) and the existing stage rule.

Limit: Olist has no cancellation timestamp, so the CANCELED stage uses the FINAL status (the same
accepted limit as stage_of). See docs/return_risk_definition.md.
"""

from opsbrain.clock import PretendClock
from opsbrain.ontology.objects import Order, Shipment
from opsbrain.ontology.stages import OrderStage, stage_of


def return_risk_proxy(order: Order, shipment: Shipment | None, clock: PretendClock) -> bool:
    """True only if the order is CANCELED at the clock's now AND its approval had happened by
    then (an approval exactly at now counts as happened). Otherwise False."""
    if stage_of(order, shipment, clock) != OrderStage.CANCELED:
        return False
    return clock.has_happened(order.approved_ts)
