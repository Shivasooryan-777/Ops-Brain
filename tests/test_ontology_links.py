"""Links and loaders on the REAL silver database. These FAIL (not skip) if the data is missing."""

import pytest

from opsbrain import config
from opsbrain.ontology import links
from opsbrain.ontology.links import (
    get_customer,
    get_order,
    get_orders_of_seller,
    get_products_for_order,
    get_seller,
    get_shipment,
)
from opsbrain.ontology.objects import Customer, Order, Product, Seller, Shipment
from opsbrain.store.db import get_connection


@pytest.fixture(scope="module")
def sample():
    """One real delivered order with items, found by plain SQL."""
    assert config.OLIST_SILVER_DB.is_file(), "silver is missing: run scripts/build_olist_silver.py"
    con = get_connection(config.OLIST_SILVER_DB, read_only=True)
    try:
        row = con.execute(
            "SELECT o.order_id, o.customer_id, i.seller_id, i.product_id FROM orders o "
            "JOIN order_items i USING (order_id) WHERE o.order_status = 'delivered' "
            "ORDER BY o.order_id LIMIT 1"
        ).fetchone()
    finally:
        con.close()
    return dict(zip(["order_id", "customer_id", "seller_id", "product_id"], row, strict=True))


def test_real_order_round_trips(sample):
    order = get_order(sample["order_id"])
    assert isinstance(order, Order) and order.customer_id == sample["customer_id"]
    customer = get_customer(order.customer_id)
    assert isinstance(customer, Customer) and customer.customer_id == sample["customer_id"]
    seller = get_seller(sample["seller_id"])
    assert isinstance(seller, Seller) and seller.seller_id == sample["seller_id"]
    shipment = get_shipment(sample["order_id"])
    assert isinstance(shipment, Shipment) and shipment.order_id == sample["order_id"]
    assert shipment.delivered_ts is not None
    products = get_products_for_order(sample["order_id"])
    assert products and all(isinstance(p, Product) for p in products)
    assert sample["product_id"] in [p.product_id for p in products]
    orders = get_orders_of_seller(sample["seller_id"])
    assert sample["order_id"] in [o.order_id for o in orders]


def test_unknown_ids_return_none_or_empty():
    assert get_order("no-such-order") is None
    assert get_customer("no-such-customer") is None
    assert get_seller("no-such-seller") is None
    assert get_shipment("no-such-order") is None
    assert get_products_for_order("no-such-order") == []
    assert get_orders_of_seller("no-such-seller") == []


def test_carrier_validity_matches_a_plain_sql_check(sample):
    con = get_connection(config.OLIST_SILVER_DB, read_only=True)
    try:
        bad = con.execute(
            "SELECT order_id FROM orders WHERE order_delivered_carrier_date < order_purchase_timestamp "
            "ORDER BY order_id LIMIT 1"
        ).fetchone()
    finally:
        con.close()
    assert get_shipment(sample["order_id"]).carrier_ts_valid is True
    if bad is not None:  # the 2.1 report says such orders exist
        assert get_shipment(bad[0]).carrier_ts_valid is False


def test_helpers_open_silver_read_only(monkeypatch, sample):
    """Every loader must ask for a read-only connection."""
    seen = []
    real = links.get_connection

    def spy(db_path, read_only=False):
        seen.append(read_only)
        return real(db_path, read_only=read_only)

    monkeypatch.setattr(links, "get_connection", spy)
    get_order(sample["order_id"])
    get_customer(sample["customer_id"])
    get_seller(sample["seller_id"])
    get_shipment(sample["order_id"])
    get_products_for_order(sample["order_id"])
    get_orders_of_seller(sample["seller_id"])
    assert seen and all(seen)


def test_link_registry_has_the_five_links():
    names = {link.name for link in links.LINKS}
    assert names == {
        "order_customer", "order_products", "order_sellers", "order_shipment", "seller_orders",
    }  # fmt: skip
    for link in links.LINKS:
        assert link.join_keys and link.cardinality
