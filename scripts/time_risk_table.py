"""Time ONE risk-table call of the UI service on the real data (Session 5.1). Measures only:
nothing is cached, optimised or changed.

Run with:
    .venv\\Scripts\\python scripts\\time_risk_table.py
    (options: --stage WITH_COURIER or PLACED, --n 10)
Reads the silver database, the predictions database and the model files READ-ONLY. The tool
call writes its audit entry into a SCRATCH app database, data/tmp/ui_timing_5_1.sqlite (created
with the demo users if missing); the pinned app databases are never opened.
The stopwatch (perf_counter, a duration, never a date) is passed in to main.

Prints the seconds of the full service call, then a breakdown using the existing tool functions:
candidate search (SQL pre-filter + stage_of), the stored-probability lookup, and the scoring step
(stored lookup again + live scoring of the rest). The breakdown is a SECOND pass, so the whole
script takes about twice one call. The stored/live counts are printed for the owner only.
"""

import argparse
import sys
from pathlib import Path
from time import perf_counter

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from opsbrain import config
from opsbrain.agent import tools
from opsbrain.agent.data_access import SilverDataAccess
from opsbrain.agent.tool_types import DEFAULT_TOP_N, ToolContext, ToolDeps
from opsbrain.store import users
from opsbrain.store.app_db import open_app_db
from opsbrain.store.order_facts import silver_order_facts
from opsbrain.store.policy import load_policy
from opsbrain.ui import service

SCRATCH_DB = config.TMP_DIR / "ui_timing_5_1.sqlite"
USER = "analyst_asha"  # a demo user with read_data


def parse_args(argv):
    parser = argparse.ArgumentParser(description="Time one risk-table call (read-only).")
    parser.add_argument("--stage", choices=tools.IN_FLIGHT_STAGES, default="WITH_COURIER")
    parser.add_argument("--n", type=int, default=DEFAULT_TOP_N)
    return parser.parse_args(argv)


def open_scratch(clock):
    """The scratch app database (never a pinned one), with the demo users."""
    conn = open_app_db(SCRATCH_DB)
    if users.get_user(conn, USER) is None:
        users.bootstrap_demo_users(conn, clock)
    return conn


def breakdown(conn, clock, deps, stage, stopwatch) -> dict:
    """The parts of top_risky_orders, timed one by one with the existing tool functions."""
    ctx = ToolContext(conn=conn, clock=clock, user_id=USER, deps=deps)
    checkpoint = tools.CHECKPOINT_OF_STAGE[stage]
    start = stopwatch()
    views = [view for view in tools.inflight_views(ctx) if view["stage"] == stage]
    after_candidates = stopwatch()
    stored = deps.data.stored_probabilities(checkpoint, [view["order_id"] for view in views])
    after_stored = stopwatch()
    scored, unscored = tools.score_candidates(ctx, checkpoint, views)
    after_scoring = stopwatch()
    return {
        "candidates": len(views),
        "stored_hits": len(stored),
        "scored_live": len(scored) - len(stored),
        "unscored": sum(unscored.values()),
        "seconds_candidates": after_candidates - start,
        "seconds_stored_lookup": after_stored - after_candidates,
        "seconds_scoring": after_scoring - after_stored,
    }


def main(argv=None, stopwatch=perf_counter) -> int:
    args = parse_args(argv)
    clock = service.demo_clock()
    deps = ToolDeps(data=SilverDataAccess(), lookup=silver_order_facts, policy=load_policy())
    conn = open_scratch(clock)
    try:
        start = stopwatch()
        view = service.risk_table(conn, clock, USER, deps, n=args.n, stage=args.stage)
        seconds = stopwatch() - start
        print(f"pretend now: {clock.now().isoformat()}; stage {args.stage}; n {args.n}")
        print(f"risk table call: status {view['status']}, rows {len(view['rows'])}, "
              f"seconds {seconds:.2f}")  # fmt: skip
        parts = breakdown(conn, clock, deps, args.stage, stopwatch)
    finally:
        conn.close()
    print(f"candidates {parts['candidates']}: stored probabilities {parts['stored_hits']}, "
          f"scored live {parts['scored_live']}, unscored {parts['unscored']}")  # fmt: skip
    print(f"breakdown seconds: candidate search {parts['seconds_candidates']:.2f}, "
          f"stored lookup {parts['seconds_stored_lookup']:.2f}, "
          f"scoring (stored lookup + live scoring) {parts['seconds_scoring']:.2f}")  # fmt: skip
    return 0 if view["status"] == "ok" else 1


if __name__ == "__main__":
    sys.exit(main())
