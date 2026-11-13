"""The business objects. Every field exists in the Olist silver layer. All models are frozen.

There are NO free-text review fields in any object (review text is untrusted outside text).
"""

from datetime import datetime

from pydantic import BaseModel, ConfigDict


class OntologyModel(BaseModel):
    """Base class: immutable, and unknown fields are an error."""

    model_config = ConfigDict(frozen=True, extra="forbid")


class Order(OntologyModel):
    order_id: str
    customer_id: str
    status: str  # final status as text, for example "delivered"
    purchase_ts: datetime
    approved_ts: datetime | None = None
    estimated_delivery_ts: datetime | None = None  # the promised delivery date


class Customer(OntologyModel):
    customer_id: str
    customer_unique_id: str
    zip_prefix: str
    city: str
    state: str
    region: str | None = None


class Seller(OntologyModel):
    seller_id: str
    zip_prefix: str
    city: str
    state: str


class Product(OntologyModel):
    product_id: str
    category: str | None = None  # Portuguese category name
    category_english: str | None = None
    weight_g: float | None = None
    length_cm: float | None = None
    height_cm: float | None = None
    width_cm: float | None = None


class Shipment(OntologyModel):
    order_id: str
    carrier_ts: datetime | None = None  # when the seller handed the order to the carrier
    delivered_ts: datetime | None = None  # when the customer received it
    # False only when the carrier timestamp is earlier than the purchase (2.1 found such orders).
    carrier_ts_valid: bool = True
