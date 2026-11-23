"""Helpers for the approval-workflow tests: a fake order lookup, a pretend-time helper, dumps."""

from datetime import datetime, timedelta
from decimal import Decimal

from opsbrain.clock import PretendClock
from opsbrain.ontology.actions import ActionName
from opsbrain.ontology.stages import OrderStage
from opsbrain.store import audit, users
from opsbrain.store.app_db import open_app_db
from opsbrain.store.order_facts import OrderFacts
from opsbrain.store.workflow_errors import OrderNotFoundError

T0 = datetime(2017, 11, 27, 0, 0, 0)

# Business rule 6.5, written out by the tests themselves.
ALLOWED_STAGE = {
    ActionName.flag_order_for_review: OrderStage.PLACED,
    ActionName.nudge_seller: OrderStage.PLACED,
    ActionName.warn_customer: OrderStage.WITH_COURIER,
    ActionName.offer_compensation: OrderStage.WITH_COURIER,
}


def at(hours=0, seconds=0) -> PretendClock:
    """A pretend clock this many hours (and seconds) after T0."""
    return PretendClock(T0 + timedelta(hours=hours, seconds=seconds))


class FakeLookup:
    """A fake order lookup whose stage and order value can be changed between calls."""

    DEFAULT_VALUE = Decimal("100.00")  # an INPUT of the tests, not a result

    def __init__(self):
        self.orders = {}
        self.calls = 0

    def set(self, order_id, stage, value=DEFAULT_VALUE):
        self.orders[order_id] = (stage, value)

    def __call__(self, order_id, clock):
        self.calls += 1
        if order_id not in self.orders:
            raise OrderNotFoundError(f"Order {order_id!r} does not exist.")
        stage, value = self.orders[order_id]
        return OrderFacts(order_id=order_id, stage=stage, order_value_brl=value)


def new_db(path):
    """A fresh app database with the four demo users."""
    conn = open_app_db(path)
    users.bootstrap_demo_users(conn, at(0))
    return conn


def params_for(action, order_id, amount="10.00", reason="customer may be affected"):
    params = {"order_id": order_id, "reason": reason}
    if action == ActionName.offer_compensation:
        params["amount_brl"] = amount
    return params


def entry_count(conn) -> int:
    return conn.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0]


def entries_since(conn, count_before) -> list:
    return audit.list_entries(conn, after_seq=count_before, limit=1000)


def dump_workflow(conn) -> dict:
    """Every row of the three workflow tables (to prove that something changed nothing)."""
    tables = {}
    for table, key in (("proposals", "proposal_id"), ("actions_taken", "action_id"),
                       ("order_overlay", "order_id")):  # fmt: skip
        tables[table] = conn.execute(f"SELECT * FROM {table} ORDER BY {key}").fetchall()
    return tables
