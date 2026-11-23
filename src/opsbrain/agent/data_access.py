"""How the tools read data. DataAccess is the interface; SilverDataAccess is the real one.

SilverDataAccess only READS: the silver and predictions databases through the read-only helper
get_connection, the ontology getters, and model/serving for live scores. Every query uses
parameters; the SQL text is built only from the fixed pieces in this file, never from user text.
Tests use a small fake with the same methods.
"""

from dataclasses import dataclass
from datetime import datetime, time
from decimal import Decimal
from typing import Protocol

from opsbrain import config
from opsbrain.agent.asof import order_view
from opsbrain.model import serving
from opsbrain.ontology.links import (
    ORDER_COLUMNS,
    get_customer,
    get_order,
    get_seller,
    get_shipment,
    make_shipment,
    order_from_row,
)
from opsbrain.ontology.objects import Order, Shipment
from opsbrain.store.db import get_connection
from opsbrain.store.order_facts import order_value_brl


@dataclass(frozen=True)
class OrderRecord:
    """The raw facts of one order. Never shown as-is: asof.order_view decides what is visible."""

    order: Order
    shipment: Shipment | None
    customer_state: str | None
    seller_ids: tuple = ()
    item_count: int = 0
    order_value_brl: Decimal | None = None


@dataclass(frozen=True)
class SellerRecord:
    seller_id: str
    state: str


@dataclass(frozen=True)
class ScoreProvenance:
    """For the owner only: how the in-flight candidates of one stage were scored.

    stored and live map order id -> probability; unscored maps reason code -> count.
    """

    stage: str
    checkpoint: str
    candidates: int
    stored: dict
    live: dict
    unscored: dict

    @property
    def scored(self) -> int:
        return len(self.stored) + len(self.live)


class DataAccess(Protocol):
    """The read methods every data access offers."""

    def get_order_record(self, order_id: str) -> OrderRecord | None: ...

    def search_order_records(
        self, now: datetime, customer_state, seller_id, after, before, limit: int
    ) -> tuple: ...

    def inflight_candidate_records(self, now: datetime, customer_state) -> list: ...

    def get_seller_record(self, seller_id: str) -> SellerRecord | None: ...

    def seller_history(self, seller_id: str, now: datetime) -> tuple: ...

    def stored_probabilities(self, checkpoint: str, order_ids: list) -> dict: ...

    def live_score(self, order_id: str, checkpoint: str): ...


# ---------------------------------------------------------------- fixed SQL pieces

# Orders with their customer's state (only the state; no customer id leaves this file).
_ORDER_SELECT = (
    f"SELECT o.{ORDER_COLUMNS.replace(', ', ', o.')}, o.order_delivered_carrier_date, "
    "o.order_delivered_customer_date, c.customer_state "
    "FROM orders o LEFT JOIN customers c ON c.customer_id = o.customer_id"
)
_STATE_FILTER = " AND c.customer_state = ?"
_SELLER_FILTER = " AND o.order_id IN (SELECT order_id FROM order_items WHERE seller_id = ?)"
_AFTER_FILTER = " AND o.order_purchase_timestamp >= ?"
_BEFORE_FILTER = " AND o.order_purchase_timestamp < ?"
_NEWEST_FIRST = " ORDER BY o.order_purchase_timestamp DESC, o.order_id ASC"

# The SUPERSET of in-flight orders: purchased by now and not delivered by now. It never decides
# the stage: stage_of does that for each candidate (canceled orders, for example, are dropped there).
_INFLIGHT_PREFILTER = (
    " WHERE o.order_purchase_timestamp <= ? "
    "AND (o.order_delivered_customer_date IS NULL OR o.order_delivered_customer_date > ?)"
)

# Seller history: LABELED orders (the existing late label) delivered STRICTLY before now, on which
# the seller sold at least one item (the same attribution as the seller features).
_SELLER_HISTORY_SQL = (
    "SELECT COUNT(*), COUNT(*) FILTER (WHERE l.is_late) FROM order_label l "
    "JOIN orders o ON o.order_id = l.order_id "
    "WHERE l.label_status = 'LABELED' AND o.order_delivered_customer_date < ? "
    "AND l.order_id IN (SELECT order_id FROM order_items WHERE seller_id = ?)"
)

# The stored predictions of the model of record, one fixed table per checkpoint.
_PREDICTION_TABLES = {"A": "pred_A_v2", "B": "pred_B_v2"}
# The checkpoint of each in-flight stage (the same as tools.CHECKPOINT_OF_STAGE).
_CHECKPOINT_OF_STAGE = {"PLACED": "A", "WITH_COURIER": "B"}


def _start_of(day) -> datetime:
    return datetime.combine(day, time(0, 0, 0))


def _record_from_row(row) -> OrderRecord:
    """Build an OrderRecord from one row of _ORDER_SELECT, with the ontology's own builders."""
    order = order_from_row(row[:6])
    shipment = make_shipment(order.order_id, row[6], row[7], order.purchase_ts)
    return OrderRecord(order=order, shipment=shipment, customer_state=row[8])


class SilverDataAccess:
    """The real data access (read-only)."""

    def __init__(self, silver_db=None, predictions_db=None):
        self.silver_db = silver_db or config.OLIST_SILVER_DB
        self.predictions_db = predictions_db or config.OLIST_PREDICTIONS_DB

    def _silver(self, sql: str, params: list) -> list:
        con = get_connection(self.silver_db, read_only=True)
        try:
            return con.execute(sql, params).fetchall()
        finally:
            con.close()

    def get_order_record(self, order_id: str) -> OrderRecord | None:
        order = get_order(order_id, self.silver_db)
        if order is None:
            return None
        customer = get_customer(order.customer_id, self.silver_db)
        sellers = self._silver(
            "SELECT DISTINCT seller_id FROM order_items WHERE order_id = ? ORDER BY seller_id",
            [order_id],
        )
        n_items = self._silver("SELECT COUNT(*) FROM order_items WHERE order_id = ?", [order_id])
        return OrderRecord(
            order=order,
            shipment=get_shipment(order_id, self.silver_db),
            customer_state=customer.state if customer is not None else None,
            seller_ids=tuple(row[0] for row in sellers),
            item_count=n_items[0][0],
            order_value_brl=order_value_brl(order_id, self.silver_db),
        )

    def search_order_records(self, now, customer_state, seller_id, after, before, limit):
        """(total matching, the first `limit` records newest first). Purchased on or before now."""
        where, params = " WHERE o.order_purchase_timestamp <= ?", [now]
        if customer_state is not None:
            where, params = where + _STATE_FILTER, params + [customer_state]
        if seller_id is not None:
            where, params = where + _SELLER_FILTER, params + [seller_id]
        if after is not None:
            where, params = where + _AFTER_FILTER, params + [_start_of(after)]
        if before is not None:
            where, params = where + _BEFORE_FILTER, params + [_start_of(before)]
        count_sql = (
            "SELECT COUNT(*) FROM orders o LEFT JOIN customers c ON c.customer_id = o.customer_id"
        )
        total = self._silver(count_sql + where, params)[0][0]
        rows = self._silver(_ORDER_SELECT + where + _NEWEST_FIRST + " LIMIT ?", params + [limit])
        return total, [_record_from_row(row) for row in rows]

    def inflight_candidate_records(self, now, customer_state) -> list:
        """A SUPERSET of the orders in flight at now (the caller decides with stage_of)."""
        sql, params = _ORDER_SELECT + _INFLIGHT_PREFILTER, [now, now]
        if customer_state is not None:
            sql, params = sql + _STATE_FILTER, params + [customer_state]
        return [_record_from_row(row) for row in self._silver(sql + _NEWEST_FIRST, params)]

    def get_seller_record(self, seller_id: str) -> SellerRecord | None:
        seller = get_seller(seller_id, self.silver_db)
        if seller is None:
            return None
        return SellerRecord(seller_id=seller.seller_id, state=seller.state)

    def seller_history(self, seller_id: str, now) -> tuple:
        """(delivered labeled orders strictly before now, how many of them were late)."""
        delivered, late = self._silver(_SELLER_HISTORY_SQL, [now, seller_id])[0]
        return delivered, late

    def stored_probabilities(self, checkpoint: str, order_ids: list) -> dict:
        """{order_id: stored calibrated probability} for the ids that have a stored v2 row."""
        if not order_ids:
            return {}
        table = _PREDICTION_TABLES[checkpoint]
        con = get_connection(self.predictions_db, read_only=True)
        try:
            rows = con.execute(
                f"SELECT order_id, p_static FROM {table} "
                "WHERE order_id IN (SELECT UNNEST(?::VARCHAR[]))",
                [list(order_ids)],
            ).fetchall()
        finally:
            con.close()
        return {order_id: float(p) for order_id, p in rows}

    def live_score(self, order_id: str, checkpoint: str):
        """The model of record scores the order now (raises serving.OrderNotScoredError)."""
        return serving.score_order(order_id, checkpoint)

    def score_provenance(self, stage: str, clock) -> ScoreProvenance:
        """FOR THE OWNER ONLY (the demo script and tests), never for a tool.

        How the in-flight candidates of one stage were scored: precomputed (stored) or computed
        now (live). This split is later knowledge (stored rows exist only for orders whose outcome
        became known), so it must never reach a ToolResult, the audit log or the assistant.
        """
        checkpoint = _CHECKPOINT_OF_STAGE[stage]
        records = self.inflight_candidate_records(clock.now(), None)
        ids = [r.order.order_id for r in records if order_view(r, clock)["stage"] == stage]
        stored = self.stored_probabilities(checkpoint, ids)
        live, unscored = {}, {}
        for order_id in ids:
            if order_id in stored:
                continue
            try:
                live[order_id] = self.live_score(order_id, checkpoint).p_static
            except serving.OrderNotScoredError as error:
                code = error.reason_code or "no_feature_row"
                unscored[code] = unscored.get(code, 0) + 1
        return ScoreProvenance(stage=stage, checkpoint=checkpoint, candidates=len(ids),
                               stored=stored, live=live, unscored=unscored)  # fmt: skip
