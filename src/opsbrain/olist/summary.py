"""The Olist silver summary report. Every number is computed by SQL from the silver database."""

from opsbrain.olist.labels import EXCLUSION_REASONS
from opsbrain.olist.tables import REASON_CODES

# Numbers the OWNER computed earlier (typed here ONLY to compare against; never reported as results).
OWNER_NUMBERS = {
    "delivered": 96478,
    "delivered_no_date": 8,
    "canceled_with_date": 6,
    "delivered_before_handover": 20,
}


def md_table(headers: list, rows: list) -> str:
    """A small markdown table. Numbers get thousands separators."""

    def cell(v):
        return f"{v:,}" if isinstance(v, int) and not isinstance(v, bool) else str(v)

    lines = ["| " + " | ".join(headers) + " |", "|" + "---|" * len(headers)]
    lines += ["| " + " | ".join(cell(v) for v in row) + " |" for row in rows]
    return "\n".join(lines)


def pct(part, whole) -> str:
    """A percentage as text, or 'n/a' when there is nothing to divide by."""
    return f"{100 * part / whole:.2f}%" if whole else "n/a"


def _one(con, sql):
    return con.execute(sql).fetchone()[0]


# ---------------------------------------------------------------- sections


def _accounting_section(con) -> str:
    cols = ", ".join(f"n_{c}" for c in REASON_CODES)
    rows = con.execute(
        f"SELECT table_name, bronze_rows, silver_rows, quarantine_rows, {cols} FROM _row_accounting"
    ).fetchall()
    ok = all(r[1] == r[2] + r[3] for r in rows)
    main = md_table(
        ["table", "bronze rows", "silver rows", "quarantine rows", "identity holds"],
        [(r[0], r[1], r[2], r[3], "yes" if r[1] == r[2] + r[3] else "NO") for r in rows],
    )
    reasons = md_table(
        ["table"] + REASON_CODES,
        [(r[0], *r[4:]) for r in rows],
    )
    return (
        "## 1. Row accounting (bronze = silver + quarantine)\n\n"
        f"{main}\n\nAll identities hold: {'yes' if ok else 'NO'}\n\n"
        f"Quarantine rows by reason code:\n\n{reasons}\n"
    )


def _referential_section(con) -> str:
    rows = con.execute(
        "SELECT check_name, orphan_rows, orphan_distinct_keys FROM _referential_checks"
    )
    rows = rows.fetchall()
    table = md_table(["link (child -> parent)", "orphan rows", "orphan distinct keys"], rows)
    bad = [r[0] for r in rows if r[1] > 0]
    verdict = "Failed checks: " + ", ".join(bad) if bad else "All referential checks passed."
    return (
        f"## 2. Referential checks (orphans are counted, never dropped)\n\n{table}\n\n{verdict}\n"
    )


def _anomaly_section(con) -> str:
    no_items = con.execute(
        "SELECT o.order_status, COUNT(*) FROM orders o WHERE NOT EXISTS "
        "(SELECT 1 FROM order_items i WHERE i.order_id = o.order_id) "
        "GROUP BY o.order_status ORDER BY 2 DESC, 1"
    ).fetchall()
    total_no_items = sum(r[1] for r in no_items)
    carrier_before = _one(
        con,
        "SELECT COUNT(*) FROM orders WHERE order_delivered_carrier_date < order_purchase_timestamp",
    )
    approved_before = _one(
        con, "SELECT COUNT(*) FROM orders WHERE order_approved_at < order_purchase_timestamp"
    )
    no_english = _one(
        con,
        "SELECT COUNT(*) FROM products WHERE product_category_name IS NOT NULL "
        "AND product_category_name_english IS NULL",
    )
    no_category = _one(con, "SELECT COUNT(*) FROM products WHERE product_category_name IS NULL")
    distinct_reviews = _one(con, "SELECT COUNT(DISTINCT review_id) FROM order_reviews")
    review_rows = _one(con, "SELECT COUNT(*) FROM order_reviews")
    payment_types = con.execute(
        "SELECT payment_type, COUNT(*) FROM order_payments GROUP BY 1 ORDER BY 2 DESC, 1"
    ).fetchall()
    return (
        "## 3. Report-only anomaly counts (no action taken)\n\n"
        f"- Orders with no items: {total_no_items:,}. By status:\n\n"
        f"{md_table(['order_status', 'orders'], no_items)}\n\n"
        f"- Orders whose carrier date is before purchase time: {carrier_before:,}\n"
        f"- Orders whose approval time is before purchase time: {approved_before:,}\n"
        f"- Products with a category but no English translation: {no_english:,}\n"
        f"- Products with no category at all: {no_category:,}\n"
        f"- Distinct review_id values: {distinct_reviews:,} vs review rows: {review_rows:,}\n"
        f"- Distinct payment_type values: {len(payment_types)}\n\n"
        f"{md_table(['payment_type', 'payment rows'], payment_types)}\n"
    )


def _label_section(con) -> str:
    status = con.execute(
        "SELECT label_status, COUNT(*) FROM order_label GROUP BY 1 ORDER BY 1"
    ).fetchall()
    reasons = dict(
        con.execute(
            "SELECT exclusion_reason, COUNT(*) FROM order_label "
            "WHERE exclusion_reason IS NOT NULL GROUP BY 1"
        ).fetchall()
    )
    late = _one(con, "SELECT COUNT(*) FROM order_label WHERE is_late")
    on_time = _one(con, "SELECT COUNT(*) FROM order_label WHERE NOT is_late")
    labeled = late + on_time
    # Impossible-sequence orders: how many WOULD have been late at face value?
    imp_total, imp_late = con.execute(
        "SELECT COUNT(*), COUNT(*) FILTER (WHERE delivered_date > promised_date) "
        "FROM order_label WHERE exclusion_reason = 'IMPOSSIBLE_SEQUENCE'"
    ).fetchone()
    rate_with = pct(late + imp_late, labeled + imp_total)
    return (
        "## 4. Late label (rule 6.1)\n\n"
        f"{md_table(['label_status', 'orders'], status)}\n\n"
        f"{md_table(['exclusion_reason', 'orders'], [(r, reasons.get(r, 0)) for r in EXCLUSION_REASONS])}\n\n"
        f"- Late: {late:,}\n- On time: {on_time:,}\n- Labeled population: {labeled:,}\n"
        f"- Late rate over the labeled population: {pct(late, labeled)}\n\n"
        "### Impossible-sequence orders (immateriality check)\n\n"
        f"- IMPOSSIBLE_SEQUENCE orders: {imp_total:,} (all listed in quarantine_order_sequence)\n"
        f"- Of these, would be late if the delivered date were taken at face value: {imp_late:,}\n"
        f"- Late rate WITHOUT them (as labeled): {pct(late, labeled)}\n"
        f"- Late rate WITH them added at face value: {rate_with}\n"
    )


def _cross_check_section(con) -> str:
    delivered = _one(con, "SELECT COUNT(*) FROM orders WHERE order_status = 'delivered'")
    no_date = _one(
        con,
        "SELECT COUNT(*) FROM orders WHERE order_status = 'delivered' "
        "AND order_delivered_customer_date IS NULL",
    )
    canceled_date = _one(
        con,
        "SELECT COUNT(*) FROM orders WHERE order_status = 'canceled' "
        "AND order_delivered_customer_date IS NOT NULL",
    )
    before_handover = _one(
        con,
        "SELECT COUNT(*) FROM orders WHERE order_status = 'delivered' "
        "AND order_delivered_customer_date < order_delivered_carrier_date",
    )
    before_purchase = _one(
        con,
        "SELECT COUNT(*) FROM orders WHERE order_status = 'delivered' "
        "AND order_delivered_customer_date < order_purchase_timestamp",
    )
    before_handover_day = _one(
        con,
        "SELECT COUNT(*) FROM orders WHERE order_status = 'delivered' "
        "AND CAST(order_delivered_customer_date AS DATE) "
        "< CAST(order_delivered_carrier_date AS DATE)",
    )
    imp_delivered, imp_other = con.execute(
        "SELECT COUNT(*) FILTER (WHERE o.order_status = 'delivered'), "
        "COUNT(*) FILTER (WHERE o.order_status <> 'delivered') FROM order_label l "
        "JOIN orders o USING (order_id) WHERE l.exclusion_reason = 'IMPOSSIBLE_SEQUENCE'"
    ).fetchone()
    missing_promised = _one(
        con,
        "SELECT COUNT(*) FROM order_label l JOIN orders o USING (order_id) "
        "WHERE o.order_status = 'delivered' AND l.exclusion_reason = 'MISSING_PROMISED_DATE'",
    )
    labeled = _one(con, "SELECT COUNT(*) FROM order_label WHERE label_status = 'LABELED'")
    labeled_not_delivered = _one(
        con,
        "SELECT COUNT(*) FROM order_label l JOIN orders o USING (order_id) "
        "WHERE l.label_status = 'LABELED' AND o.order_status <> 'delivered'",
    )
    n = OWNER_NUMBERS
    expected = n["delivered"] - n["delivered_no_date"] - n["delivered_before_handover"]
    computed = {
        "delivered": delivered,
        "delivered_no_date": no_date,
        "canceled_with_date": canceled_date,
        "delivered_before_handover": before_handover,
    }
    rows = [
        (name, n[name], computed[name], "match" if n[name] == computed[name] else "MISMATCH")
        for name in n
    ]
    rows.append(
        ("labeled orders (owner: 96,478 - 8 - 20)", expected, labeled,
         "match" if expected == labeled else "MISMATCH")
    )  # fmt: skip
    return (
        "### Cross-check against the owner's earlier numbers\n\n"
        "The owner's numbers are typed constants used only for this comparison. "
        "Computed numbers come from silver.\n\n"
        f"{md_table(['quantity', 'owner number', 'computed', 'result'], rows)}\n\n"
        "Pieces behind the labeled count (computed):\n\n"
        f"- Delivered-status orders in silver: {delivered:,}\n"
        f"- Of these, delivered before purchase: {before_purchase:,}\n"
        f"- Delivered earlier than carrier hand-over, by full timestamp: {before_handover:,}\n"
        f"- Delivered earlier than carrier hand-over, by calendar day only: "
        f"{before_handover_day:,}\n"
        f"- Difference (earlier on the same calendar day): "
        f"{before_handover - before_handover_day:,}\n"
        f"- IMPOSSIBLE_SEQUENCE orders with status delivered: {imp_delivered:,}; "
        f"with another status (not canceled/unavailable): {imp_other:,}\n"
        f"- Delivered-status orders with MISSING_PROMISED_DATE: {missing_promised:,}\n"
        f"- Labeled orders whose status is not delivered: {labeled_not_delivered:,}\n"
        "- Our rule compares full timestamps (a delivery earlier than the hand-over on the same "
        "day is impossible too). The calendar-day count above is shown for comparison. "
        "Any difference is explained by these computed pieces and is never forced.\n"
    )


def _limits_section() -> str:
    return (
        "## 5. Stated limits\n\n"
        "- Olist has no cancellation timestamp. Canceled and unavailable orders are therefore "
        "ALWAYS left out of 'in flight', using the final status. This is a small, honest "
        "approximation.\n"
        "- Timestamps are kept as given (no timezone conversion).\n"
        "- days_late is a label-side value and can never be a feature.\n"
    )


def build_summary(con) -> str:
    """The whole report as text. `con` is an open connection to the silver database."""
    parts = [
        "# Olist silver summary\n\nGenerated by code. Every number below is computed from the data.\n",
        _accounting_section(con),
        _referential_section(con),
        _anomaly_section(con),
        _label_section(con),
        _cross_check_section(con),
        _limits_section(),
    ]
    return "\n".join(parts)
