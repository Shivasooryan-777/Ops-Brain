"""Helpers for the tool tests: a fake data access, deps builders and audit-log helpers."""

from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace

from support_workflow import T0, FakeLookup, at

from opsbrain import config
from opsbrain.agent.data_access import OrderRecord, SellerRecord, SilverDataAccess
from opsbrain.agent.tool_types import ToolDeps
from opsbrain.clock import PretendClock
from opsbrain.model import serving
from opsbrain.ontology.links import make_shipment
from opsbrain.ontology.objects import Order
from opsbrain.ontology.stages import OrderStage
from opsbrain.store import audit
from opsbrain.store.order_facts import silver_order_facts
from opsbrain.store.policy import load_policy

POLICY = load_policy()
ANALYST, RAVI, MEERA, KIRAN = "analyst_asha", "manager_ravi", "manager_meera", "admin_kiran"
READ_TOOLS = ("search_orders", "get_order", "get_seller_stats", "get_risk_score",
              "list_inflight_orders", "top_risky_orders")  # fmt: skip

# Raw timestamps that give each stage at T0 (the fake clock's now) through stage_of.
_STAGE_FACTS = {
    OrderStage.PLACED: ("processing", -2, None, None),
    OrderStage.WITH_COURIER: ("shipped", -3, -1, None),
    OrderStage.DELIVERED: ("delivered", -9, -7, -2),
    OrderStage.CANCELED: ("canceled", -4, None, None),
    OrderStage.NOT_YET_PLACED: ("delivered", 3, 5, 9),  # everything in the future
}


def _day(offset):
    return None if offset is None else T0 + timedelta(days=offset)


class FakeDataAccess:
    """In-memory data with the same methods as SilverDataAccess."""

    def __init__(self):
        self.records, self.sellers, self.history = {}, {}, {}
        self.stored = {"A": {}, "B": {}}
        self.live = {}
        self.raise_on_read = None  # set to an exception to make every read fail

    def add_order(self, order_id, stage, state="SP", value=Decimal("100.00"), seller="seller_1"):
        status, purchase, carrier, delivered = _STAGE_FACTS[stage]
        order = Order(order_id=order_id, customer_id=f"cust_{order_id}", status=status,
                      purchase_ts=_day(purchase), estimated_delivery_ts=_day(20))  # fmt: skip
        shipment = make_shipment(order_id, _day(carrier), _day(delivered), order.purchase_ts)
        self.records[order_id] = OrderRecord(order=order, shipment=shipment,
                                             customer_state=state, seller_ids=(seller,),
                                             item_count=1, order_value_brl=value)  # fmt: skip

    def _check(self):
        if self.raise_on_read is not None:
            raise self.raise_on_read

    def get_order_record(self, order_id):
        self._check()
        return self.records.get(order_id)

    def search_order_records(self, now, customer_state, seller_id, after, before, limit):
        self._check()
        found = [r for r in self.records.values() if r.order.purchase_ts <= now
                 and (customer_state is None or r.customer_state == customer_state)
                 and (seller_id is None or seller_id in r.seller_ids)]  # fmt: skip
        found.sort(key=lambda r: r.order.order_id)
        found.sort(key=lambda r: r.order.purchase_ts, reverse=True)
        return len(found), found[:limit]

    def inflight_candidate_records(self, now, customer_state):
        self._check()
        return [r for r in self.records.values() if r.order.purchase_ts <= now
                and (customer_state is None or r.customer_state == customer_state)]  # fmt: skip

    def get_seller_record(self, seller_id):
        self._check()
        state = self.sellers.get(seller_id)
        return None if state is None else SellerRecord(seller_id=seller_id, state=state)

    def seller_history(self, seller_id, now):
        self._check()
        return self.history.get(seller_id, (0, 0))

    def stored_probabilities(self, checkpoint, order_ids):
        self._check()
        return {i: p for i, p in self.stored[checkpoint].items() if i in order_ids}

    def live_score(self, order_id, checkpoint):
        self._check()
        if order_id not in self.live:
            raise serving.OrderNotScoredError(order_id, checkpoint, "NO_ITEMS")
        features = [{"feature": f"f{i}", "contribution": 0.1 * i} for i in range(5)]
        return SimpleNamespace(p_static=self.live[order_id], top_features=features)


def fake_world():
    """A fake data access and a matching fake order lookup, one order per stage."""
    data, lookup = FakeDataAccess(), FakeLookup()
    for stage in OrderStage:
        order_id = f"o_{stage.value.lower()}"
        data.add_order(order_id, stage)
        lookup.set(order_id, stage)
    data.sellers["seller_1"] = "SP"
    data.history["seller_1"] = (8, 2)
    data.stored["A"]["o_placed"] = 0.12345
    data.live["o_with_courier"] = 0.54321
    data.live["o_placed"] = 0.12345
    return data, lookup


def fake_deps():
    data, lookup = fake_world()
    return ToolDeps(data=data, lookup=lookup, policy=POLICY)


def real_deps():
    return ToolDeps(data=SilverDataAccess(), lookup=silver_order_facts, policy=POLICY)


def demo_clock(days=0):
    """The pretend clock at DEMO_NOW (or that many days earlier/later)."""
    return PretendClock(config.DEMO_NOW + timedelta(days=days))


def entry_count(conn) -> int:
    return conn.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0]


def new_entries(conn, before) -> list:
    return audit.list_entries(conn, after_seq=before, limit=1000)


FAKE_NOW = at(0)  # the pretend now of the fake world (T0)
assert FAKE_NOW.now() == T0
