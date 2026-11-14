"""The operations evaluation for ONE checkpoint: policies, references, sensitivity, cost curve.

Everything here is computed by code from the TEST table (see ops_data.load_eval_table). The cost
settings come from the config file and the missed-late cost from the data (costs.derive_grounding).
"""

import numpy as np
import pandas as pd

from opsbrain.model import policies as pol
from opsbrain.model.costs import CostConfig, Grounding, threshold_pstar

MODEL_POLICIES = ("P1", "P2", "P3")
COST_CURVE_POINTS = 200
COST_CURVE_MAX = 0.5


def policy_flag_set(t: pd.DataFrame, score_col: str, pstar: float, n: int) -> dict:
    """The flags of P1, P2 and P3 for one score column."""
    scores = t[score_col].to_numpy()
    return {p: pol.policy_flags(t, scores, p, pstar, n) for p in MODEL_POLICIES}


def tallies_for(t: pd.DataFrame, flags_by_policy: dict) -> dict:
    return {p: pol.day_tally(t, f) for p, f in flags_by_policy.items()}


def _interval(tally, stat):
    point, low, high = pol.day_block_bootstrap(tally, stat)
    return {"point": point, "low": low, "high": high}


# ---------------------------------------------------------------- headline table (default costs)


def headline_table(t, tallies_model, tallies_naive, fa, ml, rescue) -> list:
    """One dict per policy (model P1-P3 and the references) at the given costs."""
    base = pol.day_tally(t, np.zeros(len(t), dtype=bool))
    rows = []

    def add(name, kind, tally):
        s = pol.totals(tally)
        row = {"policy": name, "kind": kind, **pol.headline_row(s, fa, ml, rescue)}
        row["saving_ci"] = _interval(tally, pol.stat_saving_per_order(fa, ml, rescue))
        if kind == "model":
            row["precision_ci"] = _interval(tally, pol.stat_precision)
            row["recall_ci"] = _interval(tally, pol.stat_recall)
        rows.append(row)

    for p in MODEL_POLICIES:
        add(f"model {p}", "model", tallies_model[p])
    add("FLAG_NONE", "reference", pol.tally_flag_none(base))
    add("FLAG_ALL", "reference", pol.tally_flag_all(base))
    for p in MODEL_POLICIES:
        add(
            f"RANDOM, same volume as {p}",
            "reference",
            pol.tally_random_same_volume(tallies_model[p]),
        )
    for p in MODEL_POLICIES:
        add(f"naive baseline {p}", "reference", tallies_naive[p])
    return rows


# ---------------------------------------------------------------- precision at N and lift


def _month_labels(tally: pd.DataFrame):
    return pd.Index(tally.index).strftime("%Y-%m")


def _precision_cells(model_tally, naive_tally):
    random_tally = pol.tally_random_same_volume(model_tally)
    s_model, s_naive, s_random = (pol.totals(x) for x in (model_tally, naive_tally, random_tally))
    base_rate = s_model["late"] / s_model["n"]
    out = {"late_rate": base_rate, "model_ci": _interval(model_tally, pol.stat_precision)}
    for key, s in (("model", s_model), ("naive", s_naive), ("random", s_random)):
        precision = float(pol._safe_ratio(s["tp"], s["flagged"]))
        out[key] = precision
        out[f"{key}_lift"] = precision / base_rate if base_rate > 0 else float("nan")
    return out


def precision_at_n(t, model_flags_by_n: dict, naive_flags_by_n: dict) -> dict:
    """For each N: overall and per decision month: model, naive and random precision and lift."""
    result = {}
    for n, model_flags in model_flags_by_n.items():
        model_tally = pol.day_tally(t, model_flags)
        naive_tally = pol.day_tally(t, naive_flags_by_n[n])
        months = {}
        labels = _month_labels(model_tally)
        for month in sorted(set(labels)):
            keep = labels == month
            months[month] = _precision_cells(model_tally[keep], naive_tally[keep])
        result[n] = {"overall": _precision_cells(model_tally, naive_tally), "months": months}
    return result


# ---------------------------------------------------------------- sensitivity


def _saving(tally, fa: float, ml: float, rescue: float) -> float:
    """Saving per order versus FLAG_NONE of a policy tally at the given costs."""
    return pol.headline_row(pol.totals(tally), fa, ml, rescue)["saving_per_order"]


def sensitivity(t, costs: CostConfig, ml: float, n: int) -> dict:
    """Saving per order of P1, P2, P3 in the 9 cost combinations, plus the three comparisons.

    For every combination the cost-optimal threshold p* is recomputed, for the model AND for the
    naive baseline, and the random reference uses the model policy's daily volume.
    """
    fa0, rescue = costs.false_alarm_cost, costs.rescue_rate
    grid = pol.sensitivity_grid(fa0, ml, costs.sensitivity_multipliers)
    out = {p: {"combos": []} for p in MODEL_POLICIES}
    for combo in grid:
        fa, ml_c = combo["fa"], combo["ml"]
        pstar = threshold_pstar(fa, ml_c)
        model = tallies_for(t, policy_flag_set(t, "p", pstar, n))
        naive = tallies_for(t, policy_flag_set(t, "p_base", pstar, n))
        for p in MODEL_POLICIES:
            out[p]["combos"].append({
                **combo, "pstar": pstar,
                "saving": _saving(model[p], fa, ml_c, rescue),
                "naive": _saving(naive[p], fa, ml_c, rescue),
                "random": _saving(pol.tally_random_same_volume(model[p]), fa, ml_c, rescue),
            })  # fmt: skip
    for p in MODEL_POLICIES:
        c = out[p]["combos"]
        out[p]["n_combos"] = len(c)
        out[p]["min"] = min(x["saving"] for x in c)
        out[p]["max"] = max(x["saving"] for x in c)
        out[p]["beats_none_all"] = all(x["saving"] > 0 for x in c)
        out[p]["beats_naive_all"] = all(x["saving"] > x["naive"] for x in c)
        out[p]["beats_random_all"] = all(x["saving"] > x["random"] for x in c)
    return out


def rescue_rows(tallies_model: dict, fa: float, ml: float, rates) -> list:
    """Saving per order at default costs for each rescue rate shown."""
    rows = []
    for rate in rates:
        row = {"rescue_rate": rate}
        for p in MODEL_POLICIES:
            s = pol.totals(tallies_model[p])
            row[p] = pol.headline_row(s, fa, ml, rate)["saving_per_order"]
        rows.append(row)
    return rows


# ---------------------------------------------------------------- the cost curve


def cost_curve(t: pd.DataFrame, fa: float, ml: float, rescue: float, pstar: float) -> dict:
    """Cost per order against the threshold (200 thresholds from 0 to 0.5), on TEST.

    The cheapest threshold is for INFORMATION ONLY: it is never used to choose anything.
    """
    thresholds = np.linspace(0.0, COST_CURVE_MAX, COST_CURVE_POINTS)
    p = t["p"].to_numpy()
    late = t["is_late"].to_numpy() == 1
    n, n_late = len(t), int(late.sum())
    costs_ = []
    for threshold in thresholds:
        flagged = p >= threshold
        tp = int((flagged & late).sum())
        fp = int(flagged.sum()) - tp
        costs_.append(pol.policy_cost(tp, fp, n_late - tp, fa, ml, rescue) / n)
    costs_ = np.array(costs_)
    best = int(np.argmin(costs_))
    return {
        "thresholds": thresholds, "cost": costs_,
        "flag_none": float(pol.cost_flag_none(n_late, ml) / n),
        "flag_all": float(pol.policy_cost(n_late, n - n_late, 0, fa, ml, rescue) / n),
        "pstar": pstar, "cost_at_pstar": _cost_at(t, pstar, fa, ml, rescue),
        "best_threshold": float(thresholds[best]), "best_cost": float(costs_[best]),
    }  # fmt: skip


def _cost_at(t, threshold, fa, ml, rescue) -> float:
    flagged = t["p"].to_numpy() >= threshold
    late = t["is_late"].to_numpy() == 1
    tp = int((flagged & late).sum())
    fp = int(flagged.sum()) - tp
    return float(pol.policy_cost(tp, fp, int(late.sum()) - tp, fa, ml, rescue) / len(t))


# ---------------------------------------------------------------- calibration drift and the rules


def drift_table(t: pd.DataFrame, flag_p1, n_capacity: int) -> list:
    """Per decision month: orders, P1 flags and share, flags per day, days over capacity N,
    the observed late rate and the mean predicted probability."""
    frame = pd.DataFrame({
        "month": t["day"].dt.strftime("%Y-%m"), "day": t["day"], "flag": np.asarray(flag_p1),
        "late": t["is_late"], "p": t["p"],
    })  # fmt: skip
    rows = []
    for month, g in frame.groupby("month"):
        per_day = g.groupby("day")["flag"].sum()
        rows.append({
            "month": month, "n": len(g), "flagged": int(g["flag"].sum()),
            "share_flagged": float(g["flag"].mean()),
            "flags_per_day": float(per_day.mean()),
            "days": len(per_day),
            "days_over_capacity": int((per_day > n_capacity).sum()),
            "observed": float(g["late"].mean()), "mean_pred": float(g["p"].mean()),
        })  # fmt: skip
    return rows


# ---------------------------------------------------------------- everything for one checkpoint


def evaluate_checkpoint(table: pd.DataFrame, costs: CostConfig, grounding: Grounding) -> dict:
    """All operations results for one checkpoint at the default costs and default N."""
    fa, ml, rescue = costs.false_alarm_cost, grounding.missed_late_cost, costs.rescue_rate
    n_default = costs.capacity_n_default
    pstar = threshold_pstar(fa, ml)
    t = pol.add_decision_day(table)

    model_flags = policy_flag_set(t, "p", pstar, n_default)
    naive_flags = policy_flag_set(t, "p_base", pstar, n_default)
    tallies_model = tallies_for(t, model_flags)
    tallies_naive = tallies_for(t, naive_flags)

    by_n_model = {
        n: pol.flag_top_n_per_day(t, t["p"].to_numpy(), n) for n in costs.capacity_n_values
    }
    by_n_naive = {
        n: pol.flag_top_n_per_day(t, t["p_base"].to_numpy(), n) for n in costs.capacity_n_values
    }
    return {
        "table": t, "pstar": pstar, "fa": fa, "ml": ml, "n_default": n_default,
        "flags": model_flags, "tallies": tallies_model,
        "headline": headline_table(t, tallies_model, tallies_naive, fa, ml, rescue),
        "precision_at_n": precision_at_n(t, by_n_model, by_n_naive),
        "sensitivity": sensitivity(t, costs, ml, n_default),
        "rescue": rescue_rows(tallies_model, fa, ml, costs.rescue_rates_shown),
        "cost_curve": cost_curve(t, fa, ml, rescue, pstar),
        "drift": drift_table(t, model_flags["P1"], n_default),
        "n_days": int(t["day"].nunique()), "n_orders": len(t),
    }  # fmt: skip
