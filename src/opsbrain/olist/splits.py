"""Split-candidate report: real counts for possible pretend-now / train-test cut dates.

This module chooses NOTHING. It only counts. All numbers come from SQL on the silver database.
"""

from datetime import datetime

from opsbrain.clock import PretendClock, count_in_flight
from opsbrain.olist.labels import EXCLUSION_REASONS
from opsbrain.olist.summary import md_table, pct

MIN_ORDERS_FOR_TEST_MONTH = 1000
BLACK_FRIDAY = "2017-11-24"


def candidate_cuts() -> list:
    """The first day of each month from 2017-07-01 to 2018-07-01."""
    cuts = []
    year, month = 2017, 7
    while (year, month) <= (2018, 7):
        cuts.append(datetime(year, month, 1))
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    return cuts


def _next_month(day: datetime) -> datetime:
    return datetime(day.year + (day.month == 12), day.month % 12 + 1, 1)


def _one(con, sql, params=None):
    return con.execute(sql, params or []).fetchone()[0]


# The joined view used by every query: orders + their label.
BASE = "FROM orders o JOIN order_label l USING (order_id)"


def _section_a(con) -> str:
    """Per purchase month counts."""
    reason_counts = ", ".join(
        f"COUNT(*) FILTER (WHERE l.exclusion_reason = '{r}')" for r in EXCLUSION_REASONS
    )
    rows = con.execute(
        f"SELECT strftime(date_trunc('month', o.order_purchase_timestamp), '%Y-%m') AS month, "
        f"COUNT(*), COUNT(*) FILTER (WHERE l.label_status = 'LABELED'), "
        f"COUNT(*) FILTER (WHERE l.is_late), {reason_counts} {BASE} GROUP BY 1 ORDER BY 1"
    ).fetchall()
    table = []
    for month, total, labeled, late, *excluded in rows:
        unknown_share = pct(excluded[EXCLUSION_REASONS.index("OUTCOME_UNKNOWN")], total)
        table.append((month, total, labeled, late, pct(late, labeled), *excluded, unknown_share))
    headers = ["month", "orders", "labeled", "late", "late rate"]
    headers += EXCLUSION_REASONS + ["share OUTCOME_UNKNOWN"]
    return "## A. Per purchase month\n\n" + md_table(headers, table) + "\n"


def _section_b(con) -> str:
    """Busiest purchase day."""
    day, n = con.execute(
        "SELECT CAST(order_purchase_timestamp AS DATE) AS d, COUNT(*) AS n FROM orders "
        "GROUP BY 1 ORDER BY 2 DESC, 1 LIMIT 1"
    ).fetchone()
    bf = _one(
        con,
        "SELECT COUNT(*) FROM orders WHERE CAST(order_purchase_timestamp AS DATE) = ?",
        [BLACK_FRIDAY],
    )
    verdict = "YES" if str(day) == BLACK_FRIDAY else "NO"
    return (
        "## B. Busiest purchase day\n\n"
        f"- Busiest day: {day} with {n:,} orders\n"
        f"- Orders on {BLACK_FRIDAY}: {bf:,}\n"
        f"- Is {BLACK_FRIDAY} the busiest day? {verdict}\n"
    )


def _last_test_month(con) -> datetime:
    """First day of the last purchase month that has at least 1,000 orders in total."""
    row = con.execute(
        "SELECT date_trunc('month', order_purchase_timestamp) AS m FROM orders GROUP BY 1 "
        "HAVING COUNT(*) >= ? ORDER BY 1 DESC LIMIT 1",
        [MIN_ORDERS_FOR_TEST_MONTH],
    ).fetchone()
    return row[0]


def _cut_row(con, cut: datetime, window_end: datetime) -> tuple:
    """All counts for one candidate cut date. window_end = start of the month AFTER the last."""
    train, train_late = con.execute(
        "SELECT COUNT(*), COUNT(*) FILTER (WHERE l.is_late) "
        f"{BASE} WHERE l.label_status = 'LABELED' AND o.order_delivered_customer_date < ?",
        [cut],
    ).fetchone()
    straddle = _one(
        con,
        f"SELECT COUNT(*) {BASE} WHERE l.label_status = 'LABELED' "
        "AND o.order_purchase_timestamp < ? AND o.order_delivered_customer_date >= ?",
        [cut, cut],
    )
    in_flight = count_in_flight(con, PretendClock(cut))
    test, test_late = con.execute(
        "SELECT COUNT(*), COUNT(*) FILTER (WHERE l.is_late) "
        f"{BASE} WHERE l.label_status = 'LABELED' "
        "AND o.order_purchase_timestamp >= ? AND o.order_purchase_timestamp < ?",
        [cut, window_end],
    ).fetchone()
    unknown = _one(
        con,
        f"SELECT COUNT(*) {BASE} WHERE l.exclusion_reason = 'OUTCOME_UNKNOWN' "
        "AND o.order_purchase_timestamp >= ? AND o.order_purchase_timestamp < ?",
        [cut, window_end],
    )
    months = max(0, (window_end.year - cut.year) * 12 + window_end.month - cut.month)
    bf_day = datetime.fromisoformat(BLACK_FRIDAY)
    in_window = "yes" if cut <= bf_day < window_end else "no"
    return (
        cut.strftime("%Y-%m-%d"), train, pct(train_late, train), straddle, in_flight,
        test, pct(test_late, test), months, in_window, unknown,
    )  # fmt: skip


def _section_c(con) -> str:
    last_month = _last_test_month(con)
    window_end = _next_month(last_month)
    rows = [_cut_row(con, cut, window_end) for cut in candidate_cuts()]
    headers = [
        "cut date", "train_labeled", "train late rate", "purchased before cut, delivered after",
        "in_flight_at_cut", "test_labeled", "test late rate", "test_months",
        "2017-11-24 in test window", "test orders with unknown outcome",
    ]  # fmt: skip
    return (
        "## C. Candidate cut dates\n\n"
        f"Test window ends at the end of {last_month.strftime('%Y-%m')}, the last purchase month "
        f"with at least {MIN_ORDERS_FOR_TEST_MONTH:,} orders in total.\n\n"
        "Definitions (all computed from silver):\n\n"
        "- train_labeled: labeled orders delivered strictly before the cut.\n"
        "- purchased before cut, delivered after: labeled orders purchased before the cut but "
        "delivered on or after it. These must NOT be used for training.\n"
        "- in_flight_at_cut: counted with the pretend clock (now = the cut at 00:00:00; an event "
        "exactly at now counts as happened; canceled and unavailable orders are never in flight, "
        "using their final status because Olist has no cancellation timestamp).\n"
        "- test_labeled: labeled orders purchased from the cut up to the end of the test window.\n\n"
        + md_table(headers, rows)
        + "\n"
    )


def build_split_report(con) -> str:
    """The whole report as text. `con` is an open (read-only) connection to the silver database."""
    return "\n".join(
        [
            "# Olist split candidates\n\nGenerated by code. Every number is computed from silver.\n",
            _section_a(con),
            _section_b(con),
            _section_c(con),
            "## D. Decision\n\nNo cut date is chosen by this report. The owner chooses.\n",
        ]
    )
