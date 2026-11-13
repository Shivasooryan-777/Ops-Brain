"""Links between the objects, plus read-only helpers that load objects from olist_silver.

Every helper opens the silver database READ-ONLY (through get_connection) and closes it again.
An unknown id returns None (or an empty list), never a crash.
"""

from dataclasses import dataclass

from opsbrain import config
from opsbrain.ontology.objects import Customer, Order, Product, Seller, Shipment
from opsbrain.store.db import get_connection


@dataclass(frozen=True)
class Link:
    name: str
    from_object: str
    to_object: str
    cardinality: str  # "many_to_one", "one_to_one" or "one_to_many"
    join_keys: tuple  # (table.column, table.column) pairs that join the two objects


LINKS = [
    Link("order_customer", "Order", "Customer", "many_to_one",
         (("orders.customer_id", "customers.customer_id"),)),
    Link("order_products", "Order", "Product", "many_to_many",
         (("orders.order_id", "order_items.order_id"),
          ("order_items.product_id", "products.product_id"))),
    Link("order_sellers", "Order", "Seller", "many_to_many",
         (("orders.order_id", "order_items.order_id"),
          ("order_items.seller_id", "sellers.seller_id"))),
    Link("order_shipment", "Order", "Shipment", "one_to_one",
         (("orders.order_id", "orders.order_id"),)),
    Link("seller_orders", "Seller", "Order", "one_to_many",
         (("sellers.seller_id", "order_items.seller_id"),
          ("order_items.order_id", "orders.order_id"))),
]  # fmt: skip
LINK_BY_NAME = {link.name: link for link in LINKS}


def _query(sql: str, params: list, db_path=None) -> list:
    """Run one read-only query on silver and return all rows."""
    con = get_connection(db_path or config.OLIST_SILVER_DB, read_only=True)
    try:
        return con.execute(sql, params).fetchall()
    finally:
        con.close()


ORDER_COLUMNS = (
    "order_id, customer_id, order_status, order_purchase_timestamp, "
    "order_approved_at, order_estimated_delivery_date"
)


def order_from_row(row) -> Order:
    return Order(
        order_id=row[0], customer_id=row[1], status=row[2], purchase_ts=row[3],
        approved_ts=row[4], estimated_delivery_ts=row[5],
    )  # fmt: skip


def get_order(order_id: str, db_path=None) -> Order | None:
    rows = _query(f"SELECT {ORDER_COLUMNS} FROM orders WHERE order_id = ?", [order_id], db_path)
    return order_from_row(rows[0]) if rows else None


def get_customer(customer_id: str, db_path=None) -> Customer | None:
    rows = _query(
        "SELECT customer_id, customer_unique_id, customer_zip_code_prefix, customer_city, "
        "customer_state, customer_region FROM customers WHERE customer_id = ?",
        [customer_id],
        db_path,
    )
    if not rows:
        return None
    cid, unique_id, zip_prefix, city, state, region = rows[0]
    return Customer(
        customer_id=cid, customer_unique_id=unique_id, zip_prefix=zip_prefix, city=city,
        state=state, region=region,
    )  # fmt: skip


def _seller_from_row(row) -> Seller:
    return Seller(seller_id=row[0], zip_prefix=row[1], city=row[2], state=row[3])


def get_seller(seller_id: str, db_path=None) -> Seller | None:
    rows = _query(
        "SELECT seller_id, seller_zip_code_prefix, seller_city, seller_state "
        "FROM sellers WHERE seller_id = ?",
        [seller_id],
        db_path,
    )
    return _seller_from_row(rows[0]) if rows else None


def get_products_for_order(order_id: str, db_path=None) -> list:
    """The distinct products on the order's items, sorted by product id."""
    rows = _query(
        "SELECT p.product_id, p.product_category_name, p.product_category_name_english, "
        "p.product_weight_g, p.product_length_cm, p.product_height_cm, p.product_width_cm "
        "FROM products p WHERE p.product_id IN "
        "(SELECT product_id FROM order_items WHERE order_id = ?) ORDER BY p.product_id",
        [order_id],
        db_path,
    )
    keys = ["product_id", "category", "category_english", "weight_g", "length_cm",
            "height_cm", "width_cm"]  # fmt: skip
    return [Product(**dict(zip(keys, row, strict=True))) for row in rows]


def make_shipment(order_id, carrier_ts, delivered_ts, purchase_ts) -> Shipment:
    """Build a Shipment. The carrier time is invalid only if it is earlier than the purchase."""
    valid = carrier_ts is None or carrier_ts >= purchase_ts
    return Shipment(
        order_id=order_id, carrier_ts=carrier_ts, delivered_ts=delivered_ts, carrier_ts_valid=valid
    )


def get_shipment(order_id: str, db_path=None) -> Shipment | None:
    rows = _query(
        "SELECT order_id, order_delivered_carrier_date, order_delivered_customer_date, "
        "order_purchase_timestamp FROM orders WHERE order_id = ?",
        [order_id],
        db_path,
    )
    if not rows:
        return None
    oid, carrier, delivered, purchase = rows[0]
    return make_shipment(oid, carrier, delivered, purchase)


def get_orders_of_seller(seller_id: str, db_path=None) -> list:
    """Every order that has at least one item sold by this seller, sorted by order id."""
    rows = _query(
        f"SELECT {ORDER_COLUMNS} FROM orders WHERE order_id IN "
        "(SELECT order_id FROM order_items WHERE seller_id = ?) ORDER BY order_id",
        [seller_id],
        db_path,
    )
    return [order_from_row(row) for row in rows]
