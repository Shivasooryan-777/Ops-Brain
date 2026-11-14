"""Build the operations report, the five charts, the cost-curve data and docs/limits.md.

Run with: .venv/Scripts/python scripts/run_ops_report.py
Reads olist_silver.duckdb, olist_features.duckdb and olist_predictions.duckdb READ-ONLY and the
cost file configs/ops_costs.toml. Writes only reports/ and docs/limits.md. Trains nothing.
"""

import csv
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from opsbrain import config
from opsbrain.model import (
    costs as costs_module,
)
from opsbrain.model import fairness, metrics, ops_data, ops_eval, report_ops, stress
from opsbrain.store.db import get_connection

CHECKPOINTS = ("A", "B")


def read_one(db, sql, params=None):
    con = get_connection(db, read_only=True)
    try:
        return con.execute(sql, params or []).fetchall()
    finally:
        con.close()


def fairness_for(r, n_default) -> dict:
    """Region and state tables for one checkpoint (P2 primary, P1 counts only)."""
    t = r["table"]
    flag2, flag1 = r["flags"]["P2"], r["flags"]["P1"]
    return {
        "region": fairness.group_table(t, flag2, flag1, "customer_region", fairness.region_names()),
        "state": fairness.group_table(t, flag2, flag1, "customer_state",
                                      fairness.states_to_show(t)),
        "state_min": fairness.STATE_MIN_ORDERS,
    }  # fmt: skip


def stress_for(r, costs) -> dict:
    t = r["table"]
    return {
        "windows": stress.window_table(t, r["flags"]["P1"], r["flags"]["P2"], r["fa"], r["ml"],
                                       costs.rescue_rate),
        "daily": stress.daily_table(t, r["flags"]["P2"]),
    }  # fmt: skip


def write_cost_curves(results) -> None:
    for cp in CHECKPOINTS:
        c = results[cp]["cost_curve"]
        path = config.REPORTS_DIR / f"olist_ops_cost_curve_{cp}.csv"
        with open(path, "w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            writer.writerow(["threshold", "cost_per_order"])
            for threshold, cost in zip(c["thresholds"], c["cost"], strict=True):
                writer.writerow([f"{threshold:.6f}", f"{cost:.6f}"])


def limits_facts(results, fair, stress_data, grounding, costs) -> dict:
    """Numbers for docs/limits.md, all computed here."""
    years = read_one(config.OLIST_SILVER_DB,
                     "SELECT MIN(year(order_purchase_timestamp)), MAX(year(order_purchase_timestamp)) "
                     "FROM orders")[0]  # fmt: skip
    excluded_b = read_one(
        config.OLIST_FEATURES_DB,
        "SELECT COUNT(*) FROM feature_exclusions WHERE checkpoint = 'B' "
        "AND reason_code = 'CARRIER_BEFORE_PURCHASE'",
    )[0][0]
    count = lambda cp, role: read_one(
        config.OLIST_PREDICTIONS_DB, f"SELECT COUNT(*) FROM pred_{cp}_v2 WHERE role = ?", [role]
    )[0][0]
    total = lambda cp: read_one(config.OLIST_PREDICTIONS_DB, f"SELECT COUNT(*) FROM pred_{cp}_v2")[
        0
    ][0]
    drift = results["A"]["drift"]
    lo = min(drift, key=lambda d: d["observed"])
    hi = max(drift, key=lambda d: d["observed"])
    auc = {cp: metrics.auc(results[cp]["table"]["is_late"], results[cp]["table"]["p"])
           for cp in CHECKPOINTS}  # fmt: skip
    al = [g for g in fair["B"]["state"]["rows"] if g["group"] == "AL"]
    bf = stress_data["B"]["windows"][1]
    return {
        "sensitivity": {cp: results[cp]["sensitivity"] for cp in CHECKPOINTS},
        "n_combos": results["A"]["sensitivity"]["P1"]["n_combos"],
        "unhappy_cost": costs.unhappy_customer_cost, "delta": grounding.delta,
        "year_min": years[0], "year_max": years[1],
        "late_min": lo["observed"], "late_min_month": lo["month"],
        "late_max": hi["observed"], "late_max_month": hi["month"],
        "auc_a": auc["A"], "auc_b": auc["B"], "b_excluded": excluded_b,
        "n_test_a": results["A"]["n_orders"], "n_test_b": results["B"]["n_orders"],
        "n_labeled_a": total("A"), "n_labeled_b": total("B"),
        "valid_a": count("A", "VALID"), "valid_b": count("B", "VALID"),
        "al_n_b": al[0]["n"] if al else 0, "al_gap_b": al[0]["gap"] if al else float("nan"),
        "bf_days": bf["days"],
    }  # fmt: skip


def main() -> int:
    for path in (config.OLIST_SILVER_DB, config.OLIST_FEATURES_DB, config.OLIST_PREDICTIONS_DB):
        if not path.is_file():
            print(f"Missing {path.name}: run the earlier scripts first.")
            return 1
    costs = costs_module.load_costs()
    silver = get_connection(config.OLIST_SILVER_DB, read_only=True)
    try:
        grounding = costs_module.derive_grounding(silver, costs)
        busiest = stress.busiest_purchase_days(silver)
    except costs_module.NonPositiveDeltaError as error:
        print(f"STOP: {error}")
        return 2
    finally:
        silver.close()
    pstar = costs_module.threshold_pstar(costs.false_alarm_cost, grounding.missed_late_cost)
    print(f"Grounding: delta {grounding.delta:.4f}, missed_late_cost "
          f"{grounding.missed_late_cost:.4f}, p* {pstar:.4f}")  # fmt: skip

    results = {cp: ops_eval.evaluate_checkpoint(ops_data.load_eval_table(cp), costs, grounding)
               for cp in CHECKPOINTS}  # fmt: skip
    fair = {cp: fairness_for(results[cp], costs.capacity_n_default) for cp in CHECKPOINTS}
    fair["n_default"] = costs.capacity_n_default
    stress_data = {cp: stress_for(results[cp], costs) for cp in CHECKPOINTS}
    stress_data["busiest"] = busiest
    stress_data["stages"] = stress.stage_snapshot()

    charts = report_ops.save_charts(results, fair, stress_data)
    write_cost_curves(results)
    data = {"costs": costs, "grounding": grounding, "pstar": pstar, "results": results,
            "fairness": fair, "stress": stress_data, "charts": charts}  # fmt: skip
    (config.REPORTS_DIR / "olist_ops_report.md").write_text(
        report_ops.build_ops_report(data), encoding="utf-8"
    )
    facts = limits_facts(results, fair, stress_data, grounding, costs)
    (config.PROJECT_ROOT / "docs" / "limits.md").write_text(
        report_ops.build_limits_md(facts), encoding="utf-8"
    )
    print("Done. Report: reports/olist_ops_report.md; limits: docs/limits.md")
    return 0


if __name__ == "__main__":
    sys.exit(main())
