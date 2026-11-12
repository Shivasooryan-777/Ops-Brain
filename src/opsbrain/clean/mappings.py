"""The customer's code lists, written as plain data.

Each table maps a canonical (clean) value to the spellings the customer uses.
Matching is case-insensitive, after trimming and collapsing repeated spaces
(see parsers.normalize_text). Anything not listed is "unmapped" and the row is
quarantined. The empty text and the literal text "(blank)" are NOT listed, on purpose.
"""

ORDER_STATUS = {
    "delivered": ["delivered", "dlvd", "delivrd"],
    "shipped": ["shipped", "in transit", "dispatched"],
    "canceled": ["cancelled", "canceled", "cncl"],
    "unavailable": ["unavailable", "not available"],
    "invoiced": ["invoiced", "inv raised"],
    "processing": ["processing", "in process"],
    "created": ["created", "new", "new order"],
    "approved": ["approved", "payment ok"],
}

PAYMENT_MODE = {
    "COD": ["cod", "c.o.d", "cash on delivery"],
    "PREPAID_UPI": ["upi", "prepaid-upi"],
    "PREPAID_CARD": ["card", "prepaid - card", "cc/dc"],
    "PREPAID_NETBANKING": ["netbanking", "net banking", "nb"],
}

COURIER_STATUS = {
    "delivered": ["delivered", "dlvd", "delivrd"],
    "in_transit": ["in transit", "in-transit", "transit"],
}


def build_lookup(table: dict) -> dict:
    """Turn {canonical: [spellings]} into {spelling: canonical} for fast lookup."""
    lookup = {}
    for canonical, spellings in table.items():
        for spelling in spellings:
            lookup[spelling] = canonical
    return lookup


STATUS_LOOKUP = build_lookup(ORDER_STATUS)
PAYMENT_LOOKUP = build_lookup(PAYMENT_MODE)
COURIER_LOOKUP = build_lookup(COURIER_STATUS)
