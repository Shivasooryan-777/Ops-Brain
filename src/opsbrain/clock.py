"""The pretend clock. Business logic never reads the real date: "now" is always passed in.

Assumptions (also in docs/decisions.md):
- An event exactly at "now" counts as already happened.
- Olist has no cancellation timestamp, so canceled and unavailable orders are always left out
  of "in flight", using their FINAL status. This is a small, honest approximation.
"""

from datetime import datetime

# Statuses that are never "in flight" (we only know them from the final status).
NEVER_IN_FLIGHT = ("canceled", "unavailable")


def _is_missing(value) -> bool:
    """True for None and for pandas-style NaT/NaN (which are not equal to themselves)."""
    return value is None or value != value  # noqa: PLR0124


class PretendClock:
    """A clock that always says the same time: the one given when it was created."""

    def __init__(self, now: datetime):
        # No default value on purpose: forgetting "now" must be an error.
        if not isinstance(now, datetime):
            raise TypeError("PretendClock needs an explicit datetime for 'now'.")
        if now.tzinfo is not None:
            raise ValueError("PretendClock uses plain datetimes with no timezone.")
        self._now = now

    def now(self) -> datetime:
        return self._now

    def has_happened(self, ts) -> bool:
        """True if the event has a time and that time is at or before now."""
        return not _is_missing(ts) and ts <= self._now

    def is_in_flight(self, purchase_ts, delivered_ts, status) -> bool:
        """Purchased by now, not delivered by now, and not canceled/unavailable."""
        if status in NEVER_IN_FLIGHT:
            return False
        if not self.has_happened(purchase_ts):
            return False
        return not self.has_happened(delivered_ts)


# The same rule in SQL (the clock's `now` is passed as a parameter).
IN_FLIGHT_WHERE = (
    "order_purchase_timestamp <= ? "
    "AND (order_delivered_customer_date IS NULL OR order_delivered_customer_date > ?) "
    "AND order_status NOT IN ('canceled', 'unavailable')"
)


def in_flight_order_ids(con, clock: PretendClock, orders_table: str = "orders") -> list:
    """Order ids that are in flight at the clock's now (from the silver orders table)."""
    now = clock.now()
    sql = f"SELECT order_id FROM {orders_table} WHERE {IN_FLIGHT_WHERE} ORDER BY order_id"
    return [row[0] for row in con.execute(sql, [now, now]).fetchall()]


def count_in_flight(con, clock: PretendClock, orders_table: str = "orders") -> int:
    """How many orders are in flight at the clock's now."""
    now = clock.now()
    sql = f"SELECT COUNT(*) FROM {orders_table} WHERE {IN_FLIGHT_WHERE}"
    return con.execute(sql, [now, now]).fetchone()[0]
