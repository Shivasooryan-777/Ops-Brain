"""Demonstrate the seven typed tools on the real data, in a FRESH demo database.

Run with: .venv/Scripts/python scripts/demo_tools.py
Creates data/app/opsbrain_demo_3_3.sqlite (never one of the other app databases). If that file
already exists, it prints a message and exits WITHOUT changing anything.
Every call goes through run_tool, like the assistant will in Session 3.4. Rows are chosen by SQL
at run time (no id is typed here). The pretend clock is DEMO_NOW. No language model is used.
The stored/live split of the risk scores is printed for the OWNER only; no tool shows it.
"""

import json
import sys
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from opsbrain import config
from opsbrain.agent import tools
from opsbrain.agent.data_access import SilverDataAccess
from opsbrain.agent.dispatcher import run_tool
from opsbrain.agent.tool_types import ToolContext, ToolDeps
from opsbrain.clock import PretendClock
from opsbrain.ontology.links import get_order, get_shipment
from opsbrain.ontology.stages import OrderStage, stage_of
from opsbrain.store import audit, users
from opsbrain.store.app_db import open_app_db
from opsbrain.store.approvals import approve_proposal
from opsbrain.store.db import get_connection
from opsbrain.store.order_facts import silver_order_facts
from opsbrain.store.policy import load_policy

ANALYST, RAVI, MEERA = "analyst_asha", "manager_ravi", "manager_meera"


def silver(sql, params):
    con = get_connection(config.OLIST_SILVER_DB, read_only=True)
    try:
        return con.execute(sql, params).fetchall()
    finally:
        con.close()


def first_delivered_order(clock):
    """The first order (by id) that is DELIVERED at the clock's now (confirmed with stage_of)."""
    now = clock.now()
    rows = silver(
        "SELECT order_id FROM orders WHERE order_purchase_timestamp <= ? "
        "AND order_delivered_customer_date <= ? ORDER BY order_id LIMIT 20",
        [now, now],
    )
    for (order_id,) in rows:
        if stage_of(get_order(order_id), get_shipment(order_id), clock) == OrderStage.DELIVERED:
            return order_id
    raise SystemExit("No delivered order found at DEMO_NOW.")


def show(label, result, max_rows=2):
    """Print a ToolResult compactly."""
    print(f"\n- {label}")
    print(f"  tool={result.tool} status={result.status} reason={result.reason_code} "
          f"rows={result.row_count}")  # fmt: skip
    if result.sources:
        print("  sources: " + ", ".join(source.name for source in result.sources))
    if result.message:
        print(f"  message: {result.message}")
    data = result.data
    if isinstance(data, dict) and "rows" in data:
        summary = {k: v for k, v in data.items() if k != "rows"}
        print(f"  summary: {json.dumps(summary)}")
        for row in data["rows"][:max_rows]:
            print(f"  row: {json.dumps(row)}")
    elif data is not None:
        print(f"  data: {json.dumps(data)}")
    for note in result.notes:
        print(f"  note: {note}")


def main() -> int:
    path = config.DEMO_TOOLS_DB_PATH
    if path.exists():
        print(f"The demo database already exists: {path}")
        print("Nothing was changed or deleted.")
        return 1

    clock = PretendClock(config.DEMO_NOW)
    policy = load_policy()
    deps = ToolDeps(data=SilverDataAccess(), lookup=silver_order_facts, policy=policy)
    conn = open_app_db(path)
    try:
        users.bootstrap_demo_users(conn, clock)
        print(f"Created {path} with {len(users.DEMO_USERS)} demo users; as_of = {clock.now()}")

        # Rows chosen at run time.
        ctx = ToolContext(conn=conn, clock=clock, user_id=ANALYST, deps=deps)
        inflight = {v["order_id"]: v["stage"] for v in tools.inflight_views(ctx)}
        placed = min(i for i, s in inflight.items() if s == "PLACED")  # the first by id
        courier = min(i for i, s in inflight.items() if s == "WITH_COURIER")
        seller = silver("SELECT seller_id FROM order_items WHERE order_id = ? "
                        "ORDER BY seller_id LIMIT 1", [courier])[0][0]  # fmt: skip
        state = silver("SELECT customer_state FROM customers GROUP BY customer_state "
                       "ORDER BY COUNT(*) DESC, customer_state LIMIT 1", [])[0][0]  # fmt: skip
        future = silver("SELECT order_id FROM orders WHERE order_purchase_timestamp > ? "
                        "ORDER BY order_id LIMIT 1", [clock.now()])[0][0]  # fmt: skip
        delivered = first_delivered_order(clock)
        week_ago = (clock.now().date() - timedelta(days=7)).isoformat()

        def run(user, tool, args):
            return run_tool(conn, clock, user, tool, args, deps)

        print("\n=== The seven tools ===")
        show("1 search_orders (analyst)", run(ANALYST, "search_orders",
             {"customer_state": state, "purchased_on_or_after": week_ago, "limit": 5}))  # fmt: skip
        show("2 get_order, a PLACED order (analyst)", run(ANALYST, "get_order",
                                                          {"order_id": placed}))  # fmt: skip
        show("3 get_seller_stats (analyst)", run(ANALYST, "get_seller_stats",
                                                 {"seller_id": seller}))  # fmt: skip
        show("4 get_risk_score, a WITH_COURIER order (analyst)",
             run(ANALYST, "get_risk_score", {"order_id": courier}))  # fmt: skip
        listed = run(ANALYST, "list_inflight_orders", {"limit": 5})
        show("5 list_inflight_orders (analyst)", listed)
        top_b = run(ANALYST, "top_risky_orders", {"stage": "WITH_COURIER", "n": 5})
        show("6 top_risky_orders WITH_COURIER (analyst)", top_b, max_rows=5)
        proposed = run(RAVI, "propose_action",
                       {"action_name": "warn_customer", "order_id": courier,
                        "reason": "demo: high risk of a late delivery"})  # fmt: skip
        show("7 propose_action warn_customer (manager_ravi)", proposed)

        print("\n=== Refusals and errors ===")
        show("unknown tool", run(ANALYST, "delete_everything", {}))
        show("invalid arguments (empty id and an invented role)",
             run(ANALYST, "get_order", {"order_id": "", "role": "admin"}))  # fmt: skip
        show("analyst tries propose_action", run(ANALYST, "propose_action",
             {"action_name": "flag_order_for_review", "order_id": placed, "reason": "demo"}))  # fmt: skip

        print("\n=== I cannot answer (a correct answer) ===")
        show("order purchased after DEMO_NOW", run(ANALYST, "get_order", {"order_id": future}))
        show("risk score of a DELIVERED order", run(ANALYST, "get_risk_score",
                                                    {"order_id": delivered}))  # fmt: skip
        show("unknown seller", run(ANALYST, "get_seller_stats",
                                   {"seller_id": "unknown_seller_for_demo"}))  # fmt: skip

        print("\n=== End to end: proposed by a tool, approved by a different human ===")
        proposal_id = proposed.data["proposal_id"]
        approved = approve_proposal(conn, clock, MEERA, proposal_id, "demo-3-3-key",
                                    silver_order_facts, policy)  # fmt: skip
        print(f"  manager_meera approved proposal {proposal_id}: action {approved.action_id}, "
              f"diff {json.dumps(approved.diff)}")  # fmt: skip

        print("\n=== Counts (computed by the tools) ===")
        print(f"  in flight at DEMO_NOW: {json.dumps(listed.data['counts_by_stage'])}, "
              f"total {listed.data['total_matching']}")  # fmt: skip
        top_a = run(ANALYST, "top_risky_orders", {"stage": "PLACED", "n": 5})
        for result in (top_a, top_b):
            d = result.data
            print(f"  {d['stage']} (checkpoint {d['checkpoint']}): candidates {d['candidates']}, "
                  f"scored {d['scored']}, unscored {d['unscored']} "
                  f"{json.dumps(d['unscored_reasons'])}")  # fmt: skip

        print("\n=== Stored/live split: FOR THE OWNER ONLY, NOT SHOWN TO THE ASSISTANT ===")
        print("  (read directly from the data access; it never goes into a tool result or the log)")
        for stage in tools.IN_FLIGHT_STAGES:
            split = deps.data.score_provenance(stage, clock)
            print(f"  {stage} (checkpoint {split.checkpoint}): candidates {split.candidates}, "
                  f"stored {len(split.stored)}, live {len(split.live)}, scored {split.scored}, "
                  f"unscored {json.dumps(split.unscored)}")  # fmt: skip

        check = audit.verify_chain(conn)
    finally:
        conn.close()

    print(f"\nverify_chain: ok = {check.ok}, entries checked = {check.entries_checked}, "
          f"triggers ok = {check.triggers_ok}")  # fmt: skip
    print(f"Chain head: seq={check.head_seq} hash={check.head_hash}")
    return 0 if check.ok else 2


if __name__ == "__main__":
    sys.exit(main())
