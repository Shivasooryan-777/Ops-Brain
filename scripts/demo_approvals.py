"""Demonstrate the human-approval workflow on the real Olist data, in a FRESH demo database.

Run with: .venv/Scripts/python scripts/demo_approvals.py
Creates data/app/opsbrain_demo_3_2.sqlite (never the main app database). If that file already
exists, it prints a message and exits WITHOUT changing anything.
Orders are chosen by SQL at run time (no order id is typed here). The pretend clock starts at
DEMO_NOW. Every refusal below is EXPECTED: the story shows each rule saying no.
"""

import statistics
import sys
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from opsbrain import config
from opsbrain.clock import PretendClock
from opsbrain.ontology.actions import ActionName
from opsbrain.ontology.links import ORDER_COLUMNS, make_shipment, order_from_row
from opsbrain.ontology.stages import OrderStage, stage_of
from opsbrain.store import audit, users
from opsbrain.store.app_db import open_app_db
from opsbrain.store.approvals import approve_proposal, dry_run_approval, rollback_action
from opsbrain.store.db import get_connection
from opsbrain.store.order_facts import silver_order_facts
from opsbrain.store.permissions import PermissionDeniedError
from opsbrain.store.policy import ApprovalPolicy, compensation_cap, load_policy, money_text
from opsbrain.store.proposals import propose_action
from opsbrain.store.workflow_errors import WorkflowError

FLAG, NUDGE = ActionName.flag_order_for_review, ActionName.nudge_seller
OFFER = ActionName.offer_compensation
RAVI, MEERA, KIRAN, ASHA = "manager_ravi", "manager_meera", "admin_kiran", "analyst_asha"


# ---------------------------------------------------------------- reading silver (read-only)


def silver_rows(sql, params):
    con = get_connection(config.OLIST_SILVER_DB, read_only=True)
    try:
        return con.execute(sql, params).fetchall()
    finally:
        con.close()


def orders_with_stage(clock) -> dict:
    """{order_id: stage} for every order that could be PLACED or WITH_COURIER at the clock's now.

    SQL only narrows the candidates; the stage itself always comes from the ontology's stage_of.
    """
    now = clock.now()
    rows = silver_rows(
        f"SELECT {ORDER_COLUMNS}, order_delivered_carrier_date, order_delivered_customer_date "
        "FROM orders WHERE order_purchase_timestamp <= ? "
        "AND (order_delivered_customer_date IS NULL OR order_delivered_customer_date > ?) "
        "ORDER BY order_id",
        [now, now],
    )
    stages = {}
    for row in rows:
        order = order_from_row(row[:6])
        shipment = make_shipment(order.order_id, row[6], row[7], order.purchase_ts)
        stages[order.order_id] = stage_of(order, shipment, clock)
    return stages


def order_values() -> dict:
    """{order_id: items + freight in BRL} for orders that have items."""
    rows = silver_rows(
        "SELECT order_id, SUM(price + freight_value) FROM order_items GROUP BY order_id", []
    )
    return {order_id: Decimal(str(total)) for order_id, total in rows}


def stale_candidate(clock):
    """An order PLACED at now whose hand-over happens within 23 pretend hours. (id, hand-over)."""
    now = clock.now()
    rows = silver_rows(
        "SELECT order_id, order_delivered_carrier_date FROM orders "
        "WHERE order_purchase_timestamp <= ? AND order_status NOT IN ('canceled', 'unavailable') "
        "AND order_delivered_carrier_date > ? AND order_delivered_carrier_date <= ? "
        "AND order_delivered_carrier_date >= order_purchase_timestamp "
        "ORDER BY order_delivered_carrier_date, order_id",
        [now, now, now + timedelta(hours=23)],
    )
    for order_id, carrier_ts in rows:
        if silver_order_facts(order_id, clock).stage == OrderStage.PLACED:
            return order_id, carrier_ts
    raise SystemExit("No order is handed over within 23 pretend hours after DEMO_NOW.")


# ---------------------------------------------------------------- printing


def say(number, text):
    print(f"\n{number}. {text}")


def attempt(label, call):
    """Run one step; print the result or the (expected) refusal code. Returns the result."""
    try:
        result = call()
    except PermissionDeniedError as denied:
        print(f"   {label}: DENIED by the permission check ({denied.reason}), logged")
        return None
    except WorkflowError as refused:
        print(f"   {label}: REFUSED ({refused.code}), logged")
        return None
    print(f"   {label}: OK")
    return result


def show_diff(diff):
    for item in diff:
        print(f"      {item['field']}: {item['before']} -> {item['after']}")


# ---------------------------------------------------------------- the story


def run_story(conn, policy, placed_id, courier_id, courier_value, stale_id, stale_handover):
    now = PretendClock(config.DEMO_NOW)
    lookup = silver_order_facts

    def params(order_id, amount=None):
        values = {"order_id": order_id, "reason": "demo: the order may arrive late"}
        if amount is not None:
            values["amount_brl"] = str(amount)
        return values

    say(1, "The analyst tries to propose a review flag (analysts are read-only).")
    attempt("analyst proposes", lambda: propose_action(
        conn, now, ASHA, FLAG, params(placed_id), lookup, policy))  # fmt: skip

    say(2, "manager_ravi proposes flag_order_for_review on a PLACED order.")
    flag = attempt("ravi proposes", lambda: propose_action(
        conn, now, RAVI, FLAG, params(placed_id), lookup, policy))  # fmt: skip
    print(f"   proposal {flag.proposal_id}: {flag.status}, expires at {flag.expires_at}")

    say(3, "manager_ravi tries to approve his own proposal.")
    attempt("ravi approves own", lambda: approve_proposal(
        conn, now, RAVI, flag.proposal_id, "demo-self", lookup, policy))  # fmt: skip

    say(4, "manager_meera dry-runs the approval, then approves with key demo-key-1.")
    dry = dry_run_approval(conn, now, MEERA, flag.proposal_id, lookup, policy)
    print(f"   dry run: would succeed = {dry.would_succeed}, blocking = {dry.blocking_codes}")
    show_diff(dry.diff)
    done = attempt("meera approves", lambda: approve_proposal(
        conn, now, MEERA, flag.proposal_id, "demo-key-1", lookup, policy))  # fmt: skip
    print(f"   action {done.action_id} executed, replayed = {done.replayed}")

    say(5, "The same approval is sent again with the same key.")
    again = approve_proposal(conn, now, MEERA, flag.proposal_id, "demo-key-1", lookup, policy)
    print(f"   replayed = {again.replayed}, same action id = {again.action_id == done.action_id}")
    count = conn.execute("SELECT COUNT(*) FROM actions_taken").fetchone()[0]
    print(f"   rows in actions_taken: {count}")

    say(6, "admin_kiran rolls the action back.")
    back = rollback_action(conn, now, KIRAN, done.action_id, "demo: flagged by mistake")
    print(f"   action {back.action_id}: {back.status} by {back.rolled_back_by}")

    cap = compensation_cap(courier_value, policy)
    say(7, f"Compensation on a WITH_COURIER order (value {courier_value} BRL, cap {cap} BRL).")
    attempt("ravi proposes cap + 0.01", lambda: propose_action(
        conn, now, RAVI, OFFER, params(courier_id, cap + Decimal("0.01")), lookup, policy))  # fmt: skip
    comp = attempt("ravi proposes exactly the cap", lambda: propose_action(
        conn, now, RAVI, OFFER, params(courier_id, cap), lookup, policy))  # fmt: skip
    dry = dry_run_approval(conn, now, MEERA, comp.proposal_id, lookup, policy)
    show_diff(dry.diff)
    paid = attempt("meera approves", lambda: approve_proposal(
        conn, now, MEERA, comp.proposal_id, "demo-key-2", lookup, policy))  # fmt: skip
    print(f"   action {paid.action_id} executed")

    say(8, f"Stale approval: order PLACED now, handed to the courier at {stale_handover}.")
    stale = attempt("ravi proposes a flag", lambda: propose_action(
        conn, now, RAVI, FLAG, params(stale_id), lookup, policy))  # fmt: skip
    after = PretendClock(stale_handover + timedelta(seconds=1))
    dry = dry_run_approval(conn, after, MEERA, stale.proposal_id, lookup, policy)
    print(f"   dry run after hand-over: would succeed = {dry.would_succeed}, "
          f"blocking = {dry.blocking_codes}")  # fmt: skip
    attempt("meera approves after hand-over", lambda: approve_proposal(
        conn, after, MEERA, stale.proposal_id, "demo-key-3", lookup, policy))  # fmt: skip

    say(9, "A proposal is left to expire: the pretend clock moves 24 hours on.")
    nudge = attempt("ravi proposes a nudge", lambda: propose_action(
        conn, now, RAVI, NUDGE, params(placed_id), lookup, policy))  # fmt: skip
    later = PretendClock(config.DEMO_NOW + timedelta(hours=policy.proposal_ttl_hours))
    attempt("meera approves 24 hours later", lambda: approve_proposal(
        conn, later, MEERA, nudge.proposal_id, "demo-key-4", lookup, policy))  # fmt: skip


def print_compensation_sensitivity(policy, stages, values):
    """Informational only: the median cap at other settings. The declared values do not change."""
    courier = [oid for oid, stage in stages.items() if stage == OrderStage.WITH_COURIER]
    known = [values[oid] for oid in courier if oid in values and values[oid] > 0]
    print("\nCompensation cap, informational (orders WITH_COURIER at DEMO_NOW):")
    print(f"   orders WITH_COURIER: {len(courier)}")
    print(
        f"   of which without items (value unknown): {sum(1 for o in courier if o not in values)}"
    )
    print(f"   of which with a value above 0: {len(known)}")
    print("   median cap (BRL) by absolute-cap multiplier x fraction multiplier:")
    for cap_mult in (Decimal("0.5"), Decimal(1), Decimal(2)):
        cells = []
        for frac_mult in (Decimal("0.5"), Decimal(1), Decimal(2)):
            fraction = policy.compensation_fraction_of_order_value * frac_mult
            changed = ApprovalPolicy(
                proposal_ttl_hours=policy.proposal_ttl_hours,
                compensation_cap_brl=money_text(policy.compensation_cap_brl * cap_mult),
                compensation_fraction_of_order_value=str(min(fraction, Decimal(1))),
            )
            median = statistics.median(compensation_cap(v, changed) for v in known)
            cells.append(f"fraction x{frac_mult}: {median}")
        print(f"      cap x{cap_mult}: " + " | ".join(cells))


def main() -> int:
    path = config.DEMO_APPROVALS_DB_PATH
    if path.exists():
        print(f"The demo database already exists: {path}")
        print("Nothing was changed or deleted.")
        return 1

    policy = load_policy()
    now = PretendClock(config.DEMO_NOW)
    stages, values = orders_with_stage(now), order_values()
    stale_id, stale_handover = stale_candidate(now)
    placed = [o for o, s in stages.items() if s == OrderStage.PLACED and o != stale_id]
    courier = [o for o, s in stages.items() if s == OrderStage.WITH_COURIER and o in values]
    placed_id, courier_id = placed[0], courier[0]  # the first by order id

    conn = open_app_db(path)
    try:
        users.bootstrap_demo_users(conn, now)
        print(f"Created {path} with {len(users.DEMO_USERS)} demo users; pretend now = {now.now()}")
        run_story(conn, policy, placed_id, courier_id, values[courier_id], stale_id,
                  stale_handover)  # fmt: skip
        result = audit.verify_chain(conn)
        by_status = conn.execute(
            "SELECT status, COUNT(*) FROM proposals GROUP BY status ORDER BY status"
        ).fetchall()
    finally:
        conn.close()

    print(f"\nverify_chain: ok = {result.ok}, entries checked = {result.entries_checked}, "
          f"triggers ok = {result.triggers_ok}")  # fmt: skip
    print(f"Chain head: seq={result.head_seq} hash={result.head_hash}")
    print("Proposals by status: " + ", ".join(f"{s} {n}" for s, n in by_status))
    print_compensation_sensitivity(policy, stages, values)
    return 0 if result.ok else 2


if __name__ == "__main__":
    sys.exit(main())
