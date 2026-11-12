"""The late label (business rule 6.1). The rule is written ONCE, in SQL, in this file.

The tests run the very same SQL on tiny in-memory tables.
days_late is a LABEL-side value. It must never be used as a feature.
"""

# Exclusion reasons, in the order they are checked (the first match wins).
EXCLUSION_REASONS = [
    "EXCLUDED_CANCELED",
    "EXCLUDED_UNAVAILABLE",
    "IMPOSSIBLE_SEQUENCE",
    "OUTCOME_UNKNOWN",
    "DELIVERED_NO_DATE",
    "MISSING_PROMISED_DATE",
]


def label_sql(orders_table: str = "orders") -> str:
    """SQL that returns one label row per order of `orders_table` (silver orders columns)."""
    return f"""
WITH base AS (
    SELECT order_id,
           order_status,
           order_purchase_timestamp AS purchase_ts,
           order_delivered_carrier_date AS carrier_ts,
           order_delivered_customer_date AS delivered_ts,
           CAST(order_estimated_delivery_date AS DATE) AS promised_date,
           CAST(order_delivered_customer_date AS DATE) AS delivered_date
    FROM {orders_table}
),
reasoned AS (
    SELECT *,
           CASE
               WHEN order_status = 'canceled' THEN 'EXCLUDED_CANCELED'
               WHEN order_status = 'unavailable' THEN 'EXCLUDED_UNAVAILABLE'
               WHEN delivered_ts IS NOT NULL
                    AND (delivered_ts < purchase_ts
                         OR (carrier_ts IS NOT NULL AND delivered_ts < carrier_ts))
                    THEN 'IMPOSSIBLE_SEQUENCE'
               WHEN order_status IN ('created', 'approved', 'invoiced', 'processing', 'shipped')
                    THEN 'OUTCOME_UNKNOWN'
               WHEN order_status = 'delivered' AND delivered_ts IS NULL THEN 'DELIVERED_NO_DATE'
               WHEN promised_date IS NULL THEN 'MISSING_PROMISED_DATE'
           END AS exclusion_reason
    FROM base
)
SELECT order_id,
       purchase_ts,
       promised_date,
       delivered_date,
       CASE WHEN exclusion_reason IS NULL THEN 'LABELED' ELSE 'EXCLUDED' END AS label_status,
       CASE WHEN exclusion_reason IS NULL THEN delivered_date > promised_date END AS is_late,
       CASE WHEN exclusion_reason IS NULL
            THEN CAST(date_diff('day', promised_date, delivered_date) AS INTEGER) END AS days_late,
       exclusion_reason
FROM reasoned
"""


def sequence_quarantine_sql(orders_table: str = "orders", label_table: str = "order_label") -> str:
    """SQL listing every order whose label reason is IMPOSSIBLE_SEQUENCE, with its timestamps."""
    return f"""
SELECT o.order_id,
       'IMPOSSIBLE_SEQUENCE' AS reason_code,
       o.order_purchase_timestamp AS purchase_ts,
       o.order_delivered_carrier_date AS carrier_ts,
       o.order_delivered_customer_date AS delivered_ts
FROM {orders_table} o
JOIN {label_table} l ON l.order_id = o.order_id
WHERE l.exclusion_reason = 'IMPOSSIBLE_SEQUENCE'
ORDER BY o.order_id
"""


def build_label_tables(con) -> None:
    """Create order_label and quarantine_order_sequence from the silver orders table."""
    con.execute(f"CREATE OR REPLACE TABLE order_label AS {label_sql()} ORDER BY order_id")
    con.execute(f"CREATE OR REPLACE TABLE quarantine_order_sequence AS {sequence_quarantine_sql()}")
