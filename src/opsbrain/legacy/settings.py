"""Constants for the legacy (Indian-style, synthetic) data generator."""

from decimal import Decimal

SEED = 20261112

# One fixed exchange rate. Approximate, display only (documented assumption).
BRL_TO_INR = Decimal("20.00")

# Each source file declares its date format (Python strftime codes).
SOURCE_A_DATE_FORMAT = "%d-%m-%Y %H:%M"
SOURCE_B_DATE_FORMAT = "%d/%m/%Y"

# Bronze table names (the loader names tables after the CSV file stems).
ORDERS_TABLE = "olist_orders_dataset"
ITEMS_TABLE = "olist_order_items_dataset"
SELLERS_TABLE = "olist_sellers_dataset"

# Fault rates: count = round(rate x number of base rows). Order matters (applied in this order).
FAULT_RATES_A = {
    "DATE_FORMAT": 0.010,
    "DATE_IMPOSSIBLE": 0.003,
    "ORDER_REF_BLANK": 0.005,
    "STATUS_JUNK": 0.003,
    "AMOUNT_JUNK": 0.005,
    "PINCODE_BAD": 0.020,
}
DUP_RATES_A = {"exact": 0.020, "stale": 0.015}

FAULT_RATES_B = {
    "DATE_FORMAT": 0.010,
    "DATE_IMPOSSIBLE": 0.003,
    "SEQUENCE_IMPOSSIBLE": 0.003,
    "ORDER_REF_BLANK": 0.005,
}
DUP_RATES_B = {"exact": 0.020, "stale": 0.015}

# Seller scenario fractions (applied to the number of sellers S).
VARIANT_SAME_AREA = 0.10
VARIANT_TWO_ROWS_SHARE = 0.10  # of the VARIANT_SAME_AREA sellers, this share get TWO variant rows
VARIANT_NO_CLUE = 0.02
TRAP_DIFFERENT_AREA = 0.03  # number of PAIRS
TRAP_SAME_PINCODE = 0.005  # number of PAIRS
SELLER_NOTE_SHARE = 0.05  # share of seller rows that get a benign note

# Payment mode shares per order.
PAYMENT_SHARES = {
    "COD": 0.40,
    "PREPAID_UPI": 0.30,
    "PREPAID_CARD": 0.20,
    "PREPAID_NETBANKING": 0.10,
}

# Columns that exist only in the legacy layer. They must NEVER be model inputs.
SYNTHETIC_COLUMNS = [
    "invoice_no",
    "payment_mode",
    "customer_pincode",
    "unit_price_inr",
    "freight_inr",
    "seller_name",
    "city",
    "pincode",
    "seller_notes",
    "awb_no",
    "courier_status",
]

FAULT_CODES = [
    "DATE_FORMAT",
    "DATE_IMPOSSIBLE",
    "SEQUENCE_IMPOSSIBLE",
    "ORDER_REF_BLANK",
    "STATUS_JUNK",
    "AMOUNT_JUNK",
    "PINCODE_BAD",
]
DUPLICATE_KINDS = ["none", "exact", "stale"]

SELLER_SCENARIOS = [
    "none",
    "variant_same_area",
    "variant_no_clue",
    "trap_different_area",
    "trap_same_pincode",
]
