"""The facts about one order that the approval workflow needs: its stage and its value.

The workflow functions receive a "lookup" function as an argument, so the tests can pass a
small fake one. The production lookup, silver_order_facts, reads the Olist silver database
READ-ONLY, builds the Order and Shipment with the existing ontology getters, and gets the stage
from the existing stage_of (the stage rules are never written a second time).
"""

from collections.abc import Callable
from decimal import Decimal

from pydantic import BaseModel, ConfigDict

from opsbrain import config
from opsbrain.clock import PretendClock
from opsbrain.ontology.links import get_order, get_shipment
from opsbrain.ontology.stages import OrderStage, stage_of
from opsbrain.store.db import get_connection
from opsbrain.store.workflow_errors import OrderNotFoundError


class OrderFacts(BaseModel):
    """order_value_brl = sum of (price + freight_value) over the items; None if no items."""

    model_config = ConfigDict(frozen=True)

    order_id: str
    stage: OrderStage
    order_value_brl: Decimal | None


# The type of a lookup: (order_id, clock) -> OrderFacts; raises OrderNotFoundError if unknown.
OrderFactsLookup = Callable[[str, PretendClock], OrderFacts]

ORDER_VALUE_SQL = "SELECT COUNT(*), SUM(price + freight_value) FROM order_items WHERE order_id = ?"


def order_value_brl(order_id: str, db_path=None) -> Decimal | None:
    """Items plus freight in BRL, read-only from silver. None if the order has no items."""
    con = get_connection(db_path or config.OLIST_SILVER_DB, read_only=True)
    try:
        n_items, total = con.execute(ORDER_VALUE_SQL, [order_id]).fetchone()
    finally:
        con.close()
    if n_items == 0 or total is None:
        return None
    return Decimal(str(total))


def silver_order_facts(order_id: str, clock: PretendClock, db_path=None) -> OrderFacts:
    """The production lookup: stage at the clock's now, and order value, from silver."""
    order = get_order(order_id, db_path)
    if order is None:
        raise OrderNotFoundError(f"Order {order_id!r} does not exist.")
    shipment = get_shipment(order_id, db_path)
    return OrderFacts(
        order_id=order.order_id,
        stage=stage_of(order, shipment, clock),
        order_value_brl=order_value_brl(order_id, db_path),
    )
