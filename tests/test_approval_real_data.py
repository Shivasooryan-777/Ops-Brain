"""The production order lookup on the REAL silver data. Orders are chosen by SQL at run time.

These tests need data/silver/olist_silver.duckdb and FAIL (never skip) if it or a needed order
is missing.
"""

from datetime import timedelta
from decimal import ROUND_DOWN, Decimal

import pytest
from support_workflow import new_db, params_for

from opsbrain import config
from opsbrain.clock import PretendClock
from opsbrain.ontology.actions import ActionName
from opsbrain.ontology.links import get_order, get_shipment
from opsbrain.ontology.stages import OrderStage, stage_of
from opsbrain.store.approvals import approve_proposal
from opsbrain.store.db import get_connection
from opsbrain.store.order_facts import silver_order_facts
from opsbrain.store.policy import compensation_cap, load_policy
from opsbrain.store.proposals import propose_action
from opsbrain.store.workflow_errors import CompensationCapError, StaleProposalError

NOW = config.DEMO_NOW
CLOCK = PretendClock(NOW)
POLICY = load_policy()

# Candidate orders per stage at NOW (the final answer always comes from stage_of below).
NOT_CANCELED = "order_status NOT IN ('canceled', 'unavailable')"
DELIVERED_LATER = "(order_delivered_customer_date IS NULL OR order_delivered_customer_date > ?)"
STAGE_SQL = {
    OrderStage.PLACED: ((
        f"order_purchase_timestamp <= ? AND {NOT_CANCELED} AND {DELIVERED_LATER} AND "
        "(order_delivered_carrier_date IS NULL OR order_delivered_carrier_date > ? "
        "OR order_delivered_carrier_date < order_purchase_timestamp)"), 3),
    OrderStage.WITH_COURIER: ((
        f"order_purchase_timestamp <= ? AND {NOT_CANCELED} AND {DELIVERED_LATER} AND "
        "order_delivered_carrier_date <= ? AND "
        "order_delivered_carrier_date >= order_purchase_timestamp"), 3),
    OrderStage.DELIVERED: ((
        f"order_purchase_timestamp <= ? AND {NOT_CANCELED} AND "
        "order_delivered_customer_date <= ?"), 2),
    OrderStage.CANCELED: (
        "order_purchase_timestamp <= ? AND order_status IN ('canceled', 'unavailable')", 1),
}  # fmt: skip


def silver_rows(sql, params):
    con = get_connection(config.OLIST_SILVER_DB, read_only=True)
    try:
        return con.execute(sql, params).fetchall()
    finally:
        con.close()


def first_order(where, n_params, extra="") -> str:
    rows = silver_rows(
        f"SELECT order_id FROM orders WHERE {where} {extra} ORDER BY order_id LIMIT 1",
        [NOW] * n_params,
    )
    assert rows, "no matching order in the real data"
    return rows[0][0]


def independent_value(order_id):
    """The test's own SQL: SUM(price) + SUM(freight_value), or None without items."""
    n, price, freight = silver_rows(
        "SELECT COUNT(*), SUM(price), SUM(freight_value) FROM order_items WHERE order_id = ?",
        [order_id],
    )[0]
    return None if n == 0 else Decimal(str(price)) + Decimal(str(freight))


def test_silver_database_exists():
    assert config.OLIST_SILVER_DB.is_file()


# 22
@pytest.mark.parametrize("stage", list(STAGE_SQL))
def test_production_facts_match_the_ontology(stage):
    where, n_params = STAGE_SQL[stage]
    order_id = first_order(where, n_params)
    facts = silver_order_facts(order_id, CLOCK)
    expected = stage_of(get_order(order_id), get_shipment(order_id), CLOCK)
    assert facts.stage == expected == stage
    assert facts.order_value_brl == independent_value(order_id)


def test_order_without_items_has_unknown_value():
    rows = silver_rows(
        "SELECT order_id FROM orders WHERE order_id NOT IN "
        "(SELECT order_id FROM order_items) ORDER BY order_id LIMIT 1", [])  # fmt: skip
    assert rows, "the real data has no order without items"
    assert silver_order_facts(rows[0][0], CLOCK).order_value_brl is None


# 23
def find_stale_candidate():
    """An order PLACED at NOW whose hand-over falls within 23 pretend hours after NOW."""
    rows = silver_rows(
        "SELECT order_id, order_delivered_carrier_date FROM orders "
        f"WHERE order_purchase_timestamp <= ? AND {NOT_CANCELED} "
        "AND order_delivered_carrier_date > ? AND order_delivered_carrier_date <= ? "
        "AND order_delivered_carrier_date >= order_purchase_timestamp "
        "ORDER BY order_delivered_carrier_date, order_id",
        [NOW, NOW, NOW + timedelta(hours=23)],
    )
    for order_id, carrier_ts in rows:
        if silver_order_facts(order_id, CLOCK).stage == OrderStage.PLACED:
            return order_id, carrier_ts
    raise AssertionError("no order is handed over within 23 pretend hours after DEMO_NOW")


@pytest.mark.parametrize("approve_after_handover", [True, False])
def test_real_stale_case(tmp_path, approve_after_handover):
    order_id, carrier_ts = find_stale_candidate()
    conn = new_db(tmp_path / "app.sqlite")  # a fresh database for each case
    action = ActionName.flag_order_for_review
    params = params_for(action, order_id, reason="real stale test")
    p = propose_action(conn, CLOCK, "manager_ravi", action, params, silver_order_facts, POLICY)
    assert p.stage_at_proposal == OrderStage.PLACED.value
    shift = timedelta(seconds=1)
    approve_at = PretendClock(carrier_ts + shift if approve_after_handover else carrier_ts - shift)
    try:
        if approve_after_handover:
            with pytest.raises(StaleProposalError) as refused:
                approve_proposal(conn, approve_at, "manager_meera", p.proposal_id, "real_key",
                                 silver_order_facts, POLICY)  # fmt: skip
            assert refused.value.stage_then == OrderStage.PLACED.value
            assert refused.value.stage_now != OrderStage.PLACED.value
        else:
            result = approve_proposal(conn, approve_at, "manager_meera", p.proposal_id,
                                      "real_key", silver_order_facts, POLICY)  # fmt: skip
            assert result.replayed is False and result.diff
    finally:
        conn.close()


# 24
def test_real_compensation_cap(tmp_path):
    where, n_params = STAGE_SQL[OrderStage.WITH_COURIER]
    order_id = first_order(where, n_params, "AND order_id IN (SELECT order_id FROM order_items)")
    value = independent_value(order_id)
    share = (value * POLICY.compensation_fraction_of_order_value).quantize(
        Decimal("0.01"), rounding=ROUND_DOWN
    )
    expected_cap = min(POLICY.compensation_cap_brl, share)
    facts = silver_order_facts(order_id, CLOCK)
    assert compensation_cap(facts.order_value_brl, POLICY) == expected_cap

    conn = new_db(tmp_path / "app.sqlite")
    action = ActionName.offer_compensation
    params = params_for(action, order_id, amount=str(expected_cap + Decimal("0.01")))
    try:
        with pytest.raises(CompensationCapError) as refused:
            propose_action(conn, CLOCK, "manager_ravi", action, params, silver_order_facts, POLICY)
        assert refused.value.code == "compensation_cap_exceeded"
    finally:
        conn.close()
