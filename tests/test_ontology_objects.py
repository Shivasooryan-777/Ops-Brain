"""Ontology objects and order stages."""

from datetime import datetime, timedelta

import pytest
from pydantic import ValidationError

from opsbrain.clock import PretendClock
from opsbrain.ontology.objects import Customer, Order, Product, Seller, Shipment
from opsbrain.ontology.stages import OrderStage, stage_of

NOW = datetime(2017, 11, 27, 12, 0, 0)
CLOCK = PretendClock(NOW)
DAY = timedelta(days=1)


def make_order(status="shipped", purchase=NOW - DAY):
    return Order(order_id="o1", customer_id="c1", status=status, purchase_ts=purchase)


def make_shipment(carrier=None, delivered=None, valid=True):
    return Shipment(
        order_id="o1", carrier_ts=carrier, delivered_ts=delivered, carrier_ts_valid=valid
    )


# ---------------------------------------------------------------- objects


def test_objects_reject_unknown_fields():
    with pytest.raises(ValidationError):
        Order(order_id="o", customer_id="c", status="x", purchase_ts=NOW, review_text="hi")
    with pytest.raises(ValidationError):
        Seller(seller_id="s", zip_prefix="1", city="a", state="SP", extra=1)
    with pytest.raises(ValidationError):
        Customer(customer_id="c", customer_unique_id="u", zip_prefix="1", city="a", state="SP", x=1)
    with pytest.raises(ValidationError):
        Product(product_id="p", review_score=5)
    with pytest.raises(ValidationError):
        Shipment(order_id="o", status="delivered")


def test_objects_reject_wrong_types():
    with pytest.raises(ValidationError):
        Order(order_id="o", customer_id="c", status="x", purchase_ts="not a date")
    with pytest.raises(ValidationError):
        Product(product_id="p", weight_g="heavy")
    with pytest.raises(ValidationError):
        Shipment(order_id="o", carrier_ts_valid="maybe")
    with pytest.raises(ValidationError):
        Order(order_id=None, customer_id="c", status="x", purchase_ts=NOW)


def test_objects_are_immutable():
    order = make_order()
    with pytest.raises(ValidationError):
        order.status = "delivered"
    shipment = make_shipment()
    with pytest.raises(ValidationError):
        shipment.carrier_ts = NOW
    seller = Seller(seller_id="s", zip_prefix="1", city="a", state="SP")
    with pytest.raises(ValidationError):
        seller.city = "b"


def test_no_object_has_a_review_field():
    for model in (Order, Customer, Seller, Product, Shipment):
        assert not any("review" in name for name in model.model_fields)


def test_shipment_has_the_required_fields():
    assert {"carrier_ts", "delivered_ts", "carrier_ts_valid"} <= set(Shipment.model_fields)


# ---------------------------------------------------------------- stages


def test_canceled_and_unavailable_are_canceled_when_purchased_by_now():
    for status in ("canceled", "unavailable"):
        # canceled wins over a delivered shipment (the status is final)
        assert stage_of(make_order(status), None, CLOCK) == OrderStage.CANCELED
        done = make_shipment(carrier=NOW - DAY, delivered=NOW - DAY)
        assert stage_of(make_order(status), done, CLOCK) == OrderStage.CANCELED


def test_canceled_or_unavailable_order_purchased_after_now_is_not_yet_placed():
    """The purchase time is checked FIRST: the final status of a not-yet-placed order is unknown."""
    for status in ("canceled", "unavailable"):
        later = make_order(status, purchase=NOW + timedelta(seconds=1))
        assert stage_of(later, None, CLOCK) == OrderStage.NOT_YET_PLACED
        far = make_order(status, purchase=NOW + DAY)
        done = make_shipment(carrier=NOW - DAY, delivered=NOW - DAY)
        assert stage_of(far, done, CLOCK) == OrderStage.NOT_YET_PLACED


def test_same_orders_purchased_at_or_before_now_are_canceled():
    for status in ("canceled", "unavailable"):
        assert stage_of(make_order(status, purchase=NOW), None, CLOCK) == OrderStage.CANCELED
        before = make_order(status, purchase=NOW - timedelta(seconds=1))
        assert stage_of(before, None, CLOCK) == OrderStage.CANCELED


def test_purchase_after_now_is_not_yet_placed():
    order = make_order(purchase=NOW + timedelta(seconds=1))
    assert stage_of(order, None, CLOCK) == OrderStage.NOT_YET_PLACED


def test_purchase_exactly_at_now_is_placed():
    assert stage_of(make_order(purchase=NOW), None, CLOCK) == OrderStage.PLACED


def test_delivered_and_boundaries():
    order = make_order("delivered")
    carrier = NOW - 3 * DAY
    assert stage_of(order, make_shipment(carrier, NOW - DAY), CLOCK) == OrderStage.DELIVERED
    # an event exactly at now counts as happened
    assert stage_of(order, make_shipment(carrier, NOW), CLOCK) == OrderStage.DELIVERED
    # delivered one second after now: not yet delivered, so with the courier
    later = make_shipment(carrier, NOW + timedelta(seconds=1))
    assert stage_of(order, later, CLOCK) == OrderStage.WITH_COURIER


def test_with_courier_and_boundaries():
    order = make_order()
    assert stage_of(order, make_shipment(NOW - DAY), CLOCK) == OrderStage.WITH_COURIER
    assert stage_of(order, make_shipment(NOW), CLOCK) == OrderStage.WITH_COURIER
    after = make_shipment(NOW + timedelta(seconds=1))
    assert stage_of(order, after, CLOCK) == OrderStage.PLACED


def test_invalid_carrier_time_stays_placed():
    shipment = make_shipment(carrier=NOW - 5 * DAY, valid=False)
    assert stage_of(make_order(), shipment, CLOCK) == OrderStage.PLACED


def test_placed_when_nothing_has_happened_yet():
    assert stage_of(make_order(), None, CLOCK) == OrderStage.PLACED
    assert stage_of(make_order(), make_shipment(), CLOCK) == OrderStage.PLACED


def test_every_stage_is_reachable():
    reached = {
        stage_of(make_order("canceled"), None, CLOCK),
        stage_of(make_order(purchase=NOW + DAY), None, CLOCK),
        stage_of(make_order(), None, CLOCK),
        stage_of(make_order(), make_shipment(NOW - DAY), CLOCK),
        stage_of(make_order(), make_shipment(NOW - 2 * DAY, NOW - DAY), CLOCK),
    }
    assert reached == set(OrderStage)
