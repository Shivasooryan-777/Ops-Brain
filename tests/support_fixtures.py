"""Helpers for tests that need a tiny hand-made silver database (scratch files in data/tmp).

Scratch files are always inside the project (data/tmp), never in the system temp folder,
and the Scratch object deletes the files it created.
"""

from datetime import datetime

from opsbrain import config
from opsbrain.olist import labels
from opsbrain.store.db import get_connection

# The silver columns the feature builder (and the label SQL) read: (name, SQL type)
SCHEMA = {
    "orders": [
        ("order_id", "VARCHAR"), ("customer_id", "VARCHAR"), ("order_status", "VARCHAR"),
        ("order_purchase_timestamp", "TIMESTAMP"), ("order_approved_at", "TIMESTAMP"),
        ("order_delivered_carrier_date", "TIMESTAMP"),
        ("order_delivered_customer_date", "TIMESTAMP"),
        ("order_estimated_delivery_date", "TIMESTAMP"),
    ],
    "order_items": [
        ("order_id", "VARCHAR"), ("order_item_id", "INTEGER"), ("product_id", "VARCHAR"),
        ("seller_id", "VARCHAR"), ("shipping_limit_date", "TIMESTAMP"),
        ("price", "DECIMAL(12,2)"), ("freight_value", "DECIMAL(12,2)"),
    ],
    "products": [
        ("product_id", "VARCHAR"), ("product_category_name", "VARCHAR"),
        ("product_category_name_english", "VARCHAR"), ("product_weight_g", "DOUBLE"),
        ("product_length_cm", "DOUBLE"), ("product_height_cm", "DOUBLE"),
        ("product_width_cm", "DOUBLE"),
    ],
    "customers": [
        ("customer_id", "VARCHAR"), ("customer_zip_code_prefix", "VARCHAR"),
        ("customer_state", "VARCHAR"), ("customer_region", "VARCHAR"),
    ],
    "sellers": [
        ("seller_id", "VARCHAR"), ("seller_zip_code_prefix", "VARCHAR"),
        ("seller_state", "VARCHAR"),
    ],
    "order_payments": [
        ("order_id", "VARCHAR"), ("payment_sequential", "INTEGER"), ("payment_type", "VARCHAR"),
        ("payment_installments", "INTEGER"), ("payment_value", "DECIMAL(12,2)"),
    ],
    "order_reviews": [
        ("review_id", "VARCHAR"), ("order_id", "VARCHAR"), ("review_score", "INTEGER"),
        ("review_creation_date", "TIMESTAMP"),
    ],
    "geolocation": [
        ("geolocation_zip_code_prefix", "VARCHAR"), ("geolocation_lat", "DOUBLE"),
        ("geolocation_lng", "DOUBLE"),
    ],
}  # fmt: skip


class Scratch:
    """Hands out file paths in data/tmp and deletes them (and their .wal files) afterwards."""

    def __init__(self, prefix: str):
        self.prefix = prefix
        self.paths = []

    def path(self, name: str):
        p = config.TMP_DIR / f"{self.prefix}_{name}.duckdb"
        config.TMP_DIR.mkdir(parents=True, exist_ok=True)
        self.paths.append(p)
        return p

    def cleanup(self) -> None:
        for p in self.paths:
            for candidate in (p, p.with_name(p.name + ".wal")):
                if candidate.is_file():
                    candidate.unlink()
        self.paths = []


def make_silver(path, **tables) -> None:
    """Create a small silver database. Each keyword is a table name with a list of dicts.

    Missing keys become NULL. Tables not given are created empty. order_label is built by the
    production label SQL, exactly like the real silver build.
    """
    if path.is_file():
        path.unlink()
    con = get_connection(path)
    try:
        for name, columns in SCHEMA.items():
            ddl = ", ".join(f'"{c}" {t}' for c, t in columns)
            con.execute(f'CREATE TABLE "{name}" ({ddl})')
            rows = tables.get(name, [])
            names = [c for c, _ in columns]
            for row in rows:
                unknown = set(row) - set(names)
                assert not unknown, f"unknown columns for {name}: {unknown}"
                marks = ", ".join("?" for _ in names)
                con.execute(f'INSERT INTO "{name}" VALUES ({marks})', [row.get(c) for c in names])
        labels.build_label_tables(con)
    finally:
        con.close()


def ts(text: str) -> datetime:
    """'2017-06-01 12:00:00' or '2017-06-01' -> datetime."""
    return datetime.fromisoformat(text)


def order(oid, purchase, promised, status="delivered", customer="C1", approved=None,
          carrier=None, delivered=None) -> dict:  # fmt: skip
    """One orders row. Times are text; missing ones are None."""
    conv = lambda x: ts(x) if x else None
    return {
        "order_id": oid, "customer_id": customer, "order_status": status,
        "order_purchase_timestamp": conv(purchase), "order_approved_at": conv(approved),
        "order_delivered_carrier_date": conv(carrier),
        "order_delivered_customer_date": conv(delivered),
        "order_estimated_delivery_date": conv(promised),
    }  # fmt: skip


def item(oid, n, product, seller, price, freight, limit="2030-01-01") -> dict:
    """One order_items row."""
    return {
        "order_id": oid, "order_item_id": n, "product_id": product, "seller_id": seller,
        "shipping_limit_date": ts(limit), "price": price, "freight_value": freight,
    }  # fmt: skip
