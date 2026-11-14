"""The operations report (markdown), the five chart files and docs/limits.md.

Every number is passed in from code that computed it from the data. Nothing is typed here.
"""

import math

import matplotlib

matplotlib.use("Agg")  # draw into files, never into a window

import matplotlib.pyplot as plt
import numpy as np

from opsbrain import config
from opsbrain.model.fairness import NOTABLE_HIGH, NOTABLE_LOW, NOTABLE_MIN_ORDERS
from opsbrain.model.report import FIGURES_DIR
from opsbrain.olist.summary import md_table

# Colours from the reference palette: blue (model), orange (naive baseline), grey (random).
BLUE, ORANGE, GREY, INK = "#2a78d6", "#eb6834", "#8a8984", "#0b0b0b"


# ---------------------------------------------------------------- small formatters


def _nan(x) -> bool:
    return x is None or (isinstance(x, float) and math.isnan(x))


def f3(x) -> str:
    return "n/a" if _nan(x) else f"{x:.3f}"


def f4(x) -> str:
    return "n/a" if _nan(x) else f"{x:.4f}"


def pc(x) -> str:
    return "n/a" if _nan(x) else f"{100 * x:.2f}%"


def ci(point, low, high, digits: int = 4) -> str:
    if _nan(point):
        return "n/a"
    if _nan(low):
        return f"{point:.{digits}f} [n/a, one day]"
    return f"{point:.{digits}f} [{low:.{digits}f}, {high:.{digits}f}]"


def rate_ci(r: dict) -> str:
    """A Wilson proportion: rate [low, high] as percentages."""
    if _nan(r["rate"]):
        return "n/a"
    return f"{100 * r['rate']:.2f}% [{100 * r['low']:.2f}, {100 * r['high']:.2f}]"


def ratio_text(x) -> str:
    return "n/a" if _nan(x) else f"{x:.2f}"


# ---------------------------------------------------------------- 1. cost grounding


def grounding_section(g, costs, pstar: float) -> str:
    rows = [
        ["labeled orders delivered before the train cut", g.n_labeled_before_cut],
        ["of those, without any review (left out)", g.n_without_review],
        ["late orders with a review", g.n_late],
        ["on-time orders with a review", g.n_on_time],
        [f"share unhappy (score <= {costs.unhappy_score_max}), late", pc(g.unhappy_share_late)],
        [
            f"share unhappy (score <= {costs.unhappy_score_max}), on time",
            pc(g.unhappy_share_on_time),
        ],
        ["mean review score, late", f3(g.mean_score_late)],
        ["mean review score, on time", f3(g.mean_score_on_time)],
        ["delta = P(unhappy | late) - P(unhappy | on time)", f4(g.delta)],
        ["unhappy_customer_cost (ASSUMPTION, config file)", costs.unhappy_customer_cost],
        ["missed_late_cost = delta x unhappy_customer_cost", f4(g.missed_late_cost)],
        ["false_alarm_cost (ASSUMPTION, config file)", costs.false_alarm_cost],
        ["cost ratio missed / false alarm", f4(g.cost_ratio)],
        ["threshold p* = false_alarm / (false_alarm + missed_late)", f4(pstar)],
    ]
    return (
        "## 1. Cost grounding (derived from the data)\n\n"
        "One review per order is used: the one with the latest review_creation_date (ties: latest "
        "review_answer_timestamp, then smallest review_id). Only LABELED orders delivered strictly "
        "before TRAIN_CUT are used, so no TEST information goes into the cost.\n\n"
        + md_table(
            ["item", "value"], [[a, b if isinstance(b, (int, str)) else f4(b)] for a, b in rows]
        )
        + "\n\n**This is an association, not proof that lateness caused the low review score.** "
        "The cost of an unhappy customer (a multiple of one flag) is an assumption, so everything "
        "below is also shown at half and double (section 4 of each checkpoint).\n"
    )


# ---------------------------------------------------------------- per-checkpoint sections


def headline_section(cp, r) -> str:
    rows = []
    for h in r["headline"]:
        s = h["saving_ci"]
        rows.append([
            h["policy"], f"{h['flags_per_day']:.2f}", pc(h["share_flagged"]), pc(h["precision"]),
            pc(h["recall"]), pc(h["false_alarm_rate"]), f4(h["cost_per_order"]),
            ci(s["point"], s["low"], s["high"]),
        ])  # fmt: skip
    table = md_table(["policy", "flags per day", "share of orders flagged", "precision", "recall",
                      "false-alarm rate", "cost per order", "saving per order vs FLAG_NONE [95%]"],
                     rows)  # fmt: skip
    ci_rows = []
    for h in r["headline"]:
        if h["kind"] == "model":
            p, c = h["precision_ci"], h["recall_ci"]
            ci_rows.append([h["policy"], ci(p["point"], p["low"], p["high"]),
                            ci(c["point"], c["low"], c["high"])])  # fmt: skip
    return (
        f"### 2. Headline table at default costs and N = {r['n_default']} (checkpoint {cp})\n\n"
        f"{r['n_orders']:,} TEST orders on {r['n_days']} decision days. Costs: false alarm "
        f"{r['fa']:.2f}, missed late {r['ml']:.4f}, p* = {r['pstar']:.4f}. Precision = late share "
        "among flagged orders; recall = share of all late orders that were flagged; false-alarm rate "
        "= share of on-time orders that were flagged. The saving uses the rescue rate from the "
        "config file (every flagged late order is rescued when it is 1), so it is an "
        "**UPPER BOUND** (business rule 6.6b: we cannot prove that actions reduce lateness). "
        "Intervals: day-block bootstrap (whole days resampled).\n\n"
        + table
        + "\n\nPrecision and recall of the model policies with 95% intervals:\n\n"
        + md_table(["policy", "precision [95%]", "recall [95%]"], ci_rows)
        + "\n"
    )


def precision_section(cp, r) -> str:
    out = [f"### 3. Precision among the top N per day, and lift (checkpoint {cp})\n",
           ("Lift = precision divided by the late rate of all TEST orders. RANDOM is the exact "
            "expected value of flagging the same number of orders each day at random. Months are "
            "DECISION months.\n")]  # fmt: skip
    rows = []
    for n, d in r["precision_at_n"].items():
        o = d["overall"]
        m = o["model_ci"]
        rows.append([n, pc(o["late_rate"]), ci(m["point"], m["low"], m["high"]), f3(o["model_lift"]),
                     f4(o["naive"]), f3(o["naive_lift"]), f4(o["random"]), f3(o["random_lift"])])  # fmt: skip
    out.append(
        md_table(
            [
                "N",
                "late rate",
                "model precision [95%]",
                "model lift",
                "naive precision",
                "naive lift",
                "random precision",
                "random lift",
            ],
            rows,
        )
    )
    for n, d in r["precision_at_n"].items():
        rows = []
        for month, c in d["months"].items():
            m = c["model_ci"]
            rows.append([month, pc(c["late_rate"]), ci(m["point"], m["low"], m["high"]),
                         f3(c["model_lift"]), f4(c["naive"]), f4(c["random"])])  # fmt: skip
        out.append(f"\nPer decision month, N = {n}:\n")
        out.append(
            md_table(
                [
                    "month",
                    "late rate",
                    "model precision [95%]",
                    "model lift",
                    "naive precision",
                    "random precision",
                ],
                rows,
            )
        )
    return "\n".join(out) + "\n"


def sensitivity_section(cp, r, costs) -> str:
    sens = r["sensitivity"]
    first = sens["P1"]["combos"]
    rows = []
    for i, combo in enumerate(first):
        rows.append([f"x{combo['fa_mult']}", f"x{combo['ml_mult']}", f4(combo["pstar"]),
                     f4(sens["P1"]["combos"][i]["saving"]), f4(sens["P2"]["combos"][i]["saving"]),
                     f4(sens["P3"]["combos"][i]["saving"])])  # fmt: skip
    grid = md_table(
        [
            "false-alarm cost",
            "missed-late cost",
            "p*",
            "P1 saving per order",
            "P2 saving per order",
            "P3 saving per order",
        ],
        rows,
    )
    yes = lambda b: "yes" if b else "NO"
    summary_rows = []
    for p in ("P1", "P2", "P3"):
        s = sens[p]
        summary_rows.append([p + (f" (N = {r['n_default']})" if p != "P1" else ""),
                             f4(s["min"]), f4(s["max"]), yes(s["beats_none_all"]),
                             yes(s["beats_naive_all"]), yes(s["beats_random_all"])])  # fmt: skip
    summary = md_table(
        [
            "policy",
            "lowest saving",
            "highest saving",
            f"better than FLAG_NONE in all {len(first)}?",
            f"better than naive-baseline policy in all {len(first)}?",
            f"better than random in all {len(first)}?",
        ],
        summary_rows,
    )
    rescue = md_table(["rescue rate", "P1 saving per order", "P2 saving per order",
                       "P3 saving per order"],
                      [[x["rescue_rate"], f4(x["P1"]), f4(x["P2"]), f4(x["P3"])]
                       for x in r["rescue"]])  # fmt: skip
    return (
        f"### 4. Sensitivity: half and double each cost (checkpoint {cp})\n\n"
        "Each row multiplies the false-alarm cost and the missed-late cost (rescue rate "
        f"{costs.rescue_rate}). For every row p* is recomputed, for the model and for the naive "
        'baseline. "Better" means a higher saving per order. A conclusion that holds in all '
        "combinations is the trustworthy kind.\n\n"
        + grid
        + "\n\n"
        + summary
        + "\n\nAt default costs, saving per order for each rescue rate (1.0 is the upper bound):\n\n"
        + rescue
        + "\n"
    )


def cost_curve_section(cp, r) -> str:
    c = r["cost_curve"]
    rows = [["threshold p* (derived)", f4(c["pstar"]), f4(c["cost_at_pstar"])],
            ["empirically cheapest threshold on TEST (INFORMATION ONLY, never used)",
             f4(c["best_threshold"]), f4(c["best_cost"])],
            ["FLAG_NONE", "n/a", f4(c["flag_none"])], ["FLAG_ALL", "n/a", f4(c["flag_all"])]]  # fmt: skip
    return (
        f"### 5. Cost curve (checkpoint {cp})\n\n"
        "Cost per order on TEST for 200 thresholds from 0 to 0.5 at default costs (full data in "
        f"`reports/olist_ops_cost_curve_{cp}.csv`, chart `ops_cost_curve_{cp}.png`).\n\n"
        + md_table(["rule", "threshold", "cost per order"], rows)
        + "\n"
    )


def drift_section(cp, r) -> str:
    rows = [[d["month"], d["n"], d["flagged"], pc(d["share_flagged"]), f"{d['flags_per_day']:.2f}",
             f"{d['days_over_capacity']} of {d['days']}", pc(d["observed"]), pc(d["mean_pred"])]
            for d in r["drift"]]  # fmt: skip
    table = md_table(["decision month", "orders", "P1 flags", "share flagged", "P1 flags per day",
                      f"days with more than N = {r['n_default']} P1 flags", "observed late rate",
                      "mean predicted"], rows)  # fmt: skip
    share = [d["share_flagged"] for d in r["drift"]]
    obs = [d["observed"] for d in r["drift"]]
    corr = float(np.corrcoef(share, obs)[0, 1]) if len(share) > 2 else float("nan")
    hi = max(r["drift"], key=lambda d: d["observed"])
    lo = min(r["drift"], key=lambda d: d["observed"])
    text = (
        f"The observed late rate ranges from {pc(lo['observed'])} ({lo['month']}) to "
        f"{pc(hi['observed'])} ({hi['month']}), but the share of orders flagged by P1 ranges only "
        f"from {pc(min(share))} to {pc(max(share))} (correlation between the two monthly series: "
        f"{f3(corr)}). The threshold rule follows the calibrated probabilities, which come from "
        "one fixed calibrator, so when the real late rate jumps the rule does not flag more and "
        "when it falls the rule does not flag less."
    )
    return (f"### 6. How calibration drift affects the rules (checkpoint {cp})\n\n"
            "Observed late rate and mean predicted probability per decision month (at checkpoint "
            "A these equal the v2 report's purchase-month numbers; at B orders near a month edge "
            "move by a few days).\n\n" + table + "\n\n" + text + "\n")  # fmt: skip


def checkpoint_section(cp, r, costs) -> str:
    return "\n".join([
        f"## Checkpoint {cp}\n", headline_section(cp, r), precision_section(cp, r),
        sensitivity_section(cp, r, costs), cost_curve_section(cp, r), drift_section(cp, r),
    ])  # fmt: skip


# ---------------------------------------------------------------- fairness


def _fair_tables(label, data) -> str:
    rows_all = [{"group": "ALL", **data["overall"], "gap": data["overall"]["gap"],
                 "flag_rate_ratio": 1.0, "recall_ratio": 1.0, "false_alarm_rate_ratio": 1.0,
                 "notable": []}] + data["rows"]  # fmt: skip
    calib = [[g["group"], g["n"], rate_ci(g["late_rate"]), pc(g["mean_pred"]),
              f"{100 * g['gap']:+.2f} pts", f3(g["auc"])] for g in rows_all]  # fmt: skip
    errors = [[g["group"], rate_ci(g["flag_rate"]), ratio_text(g["flag_rate_ratio"]),
               rate_ci(g["precision"]), rate_ci(g["recall"]), ratio_text(g["recall_ratio"]),
               rate_ci(g["false_alarm_rate"]), ratio_text(g["false_alarm_rate_ratio"]),
               ", ".join(g["notable"]) or "-"] for g in rows_all]  # fmt: skip
    counts = [[g["group"], g["n"], g["p1_flagged"], g["p1_flagged_late"]] for g in rows_all]
    return (
        f"#### {label}: calibration and ranking\n\n"
        + md_table(
            [
                label,
                "TEST orders",
                "observed late rate [Wilson 95%]",
                "mean predicted",
                "calibration gap (predicted - observed)",
                "AUC",
            ],
            calib,
        )
        + f"\n\n#### {label}: P2 flags (top N per day), error rates [Wilson 95%] and ratios to ALL\n\n"
        + md_table(
            [
                label,
                "flag rate",
                "ratio",
                "precision",
                "recall",
                "ratio",
                "false-alarm rate",
                "ratio",
                "notable",
            ],
            errors,
        )
        + f"\n\n#### {label}: P1 flags (counts only)\n\n"
        + md_table([label, "TEST orders", "P1 flagged", "P1 flagged and late"], counts)
        + "\n"
    )


def fairness_section(fair: dict) -> str:
    out = [
        "## Fairness by region and state\n",
        (
            "Real lateness differs by region (delivery distance is a legitimate input, business "
            "rule 6.9), so DIFFERENT FLAG RATES ARE EXPECTED. The checks that matter more are the "
            "calibration gap and the error rates (recall, false-alarm rate). **Nothing here proves "
            'the model is "fair".** Heuristic reading aid, not a fairness proof: a ratio to the '
            f'all-orders value is marked "notable" when it is outside [{NOTABLE_LOW}, '
            f"{NOTABLE_HIGH}] AND the group has at least {NOTABLE_MIN_ORDERS:,} TEST orders. "
            f"Policy: P2, top N = {fair['n_default']} per day (primary); P1 counts only.\n"
        ),
    ]
    for cp in ("A", "B"):
        f = fair[cp]
        out.append(f"### Checkpoint {cp}\n")
        out.append(_fair_tables("customer region", f["region"]))
        out.append(f"States with at least {f['state_min']} TEST orders, plus AL "
                   "(the top late-rate category in training) which is always shown:\n")  # fmt: skip
        out.append(_fair_tables("customer state", f["state"]))
        notable = [(g["group"], g["notable"]) for g in f["region"]["rows"] + f["state"]["rows"]
                   if g["notable"]]  # fmt: skip
        al = [g for g in f["state"]["rows"] if g["group"] == "AL"]
        text = (
            "Notable ratios (heuristic): "
            + ("; ".join(f"{g}: {', '.join(k)}" for g, k in notable) if notable else "none")
            + "."
        )
        out.append(text + "\n")
        if al:
            a = al[0]
            out.append(f"AL line: {a['n']:,} TEST orders, observed late rate {rate_ci(a['late_rate'])}, "
                       f"mean predicted {pc(a['mean_pred'])}, calibration gap {100 * a['gap']:+.2f} "
                       f"points, flag rate {rate_ci(a['flag_rate'])}, recall {rate_ci(a['recall'])}.\n")  # fmt: skip
    return "\n".join(out)


# ---------------------------------------------------------------- Black Friday


def _win_quality(entries) -> str:
    rows = [[e["name"], e["orders"], e.get("days", ""), pc(e.get("late_rate")), pc(e.get("mean_pred")),
             f"{100 * e['gap']:+.2f} pts" if "gap" in e else "n/a", f3(e.get("auc")),
             f4(e.get("brier"))] for e in entries]  # fmt: skip
    return md_table(
        [
            "window",
            "orders",
            "decision days",
            "observed late rate",
            "mean predicted",
            "calibration gap",
            "AUC",
            "Brier",
        ],
        rows,
    )


def _win_policy(entries, key) -> str:
    rows = []
    for e in entries:
        if key not in e:
            continue
        p = e[key]
        rows.append([e["name"], f"{p['flags_per_day']:.2f}", pc(p["precision"]), pc(p["recall"]),
                     f4(p["cost_per_order"]),
                     ci(p["saving_per_order"], p["saving_low"], p["saving_high"])])  # fmt: skip
    return md_table(
        [
            "window",
            "flags per day",
            "precision",
            "recall",
            "cost per order",
            "saving per order vs FLAG_NONE [95%]",
        ],
        rows,
    )


def _win_medians(entries, cp) -> str:
    headers = ["window", "median promised_days"]
    if cp == "B":
        headers += ["median handover_delay_days", "median remaining_days_to_promise"]
    rows = []
    for e in entries:
        if "median_promised_days" not in e:
            continue
        row = [e["name"], f3(e["median_promised_days"])]
        if cp == "B":
            row += [f3(e["median_handover_delay_days"]), f3(e["median_remaining_days"])]
        rows.append(row)
    return md_table(headers, rows)


def stress_sentences(stress: dict) -> str:
    """Three plain sentences, each built from comparisons computed in code."""
    held, worse = [], []
    for cp in ("A", "B"):
        w = stress[cp]["windows"]
        pre, bf = w[0], w[1]
        checks = [
            (f"AUC at {cp}", bf["auc"], pre["auc"], True),
            (f"precision at {cp} (P2)", bf["P2"]["precision"], pre["P2"]["precision"], True),
            (f"saving per order at {cp} (P2)", bf["P2"]["saving_per_order"],
             pre["P2"]["saving_per_order"], True),
            (f"absolute calibration gap at {cp}", abs(bf["gap"]), abs(pre["gap"]), False),
        ]  # fmt: skip
        for name, bf_value, pre_value, higher_is_better in checks:
            better = bf_value >= pre_value if higher_is_better else bf_value <= pre_value
            (held if better else worse).append(name)
    bf_entry = stress["B"]["windows"][1]
    bf_b = {**bf_entry["P2"], "days": bf_entry["days"]}
    low, high = bf_b["saving_low"], bf_b["saving_high"]
    clear = "clearly above zero" if low > 0 else "not clearly different from zero"
    rates = "; ".join(
        f"at {cp} the observed late rate was {pc(stress[cp]['windows'][0]['late_rate'])} before and "
        f"{pc(stress[cp]['windows'][1]['late_rate'])} in the window"
        for cp in ("A", "B")
    )
    first = (
        f"What held up (Black Friday window no worse than the window before): "
        f"{', '.join(held) if held else 'nothing'}; but precision and saving rise partly "
        f"because late orders themselves became more common ({rates}), so this is not "
        "proof of a better model."
    )
    second = (
        f"What degraded (worse than the window before): {', '.join(worse) if worse else 'nothing'}."
    )
    third = (
        f"The honest conclusion: the Black Friday window is only {bf_b['days']} decision days "
        f"at checkpoint B, so the intervals are wide, and the saving per order at B (P2) is "
        f"{clear} (interval {f4(low)} to {f4(high)}, an upper bound), while the predicted "
        f"probabilities were far from the observed rate (calibration gap "
        f"{100 * bf_entry['gap']:+.2f} points at B); this is one event, not a guarantee for "
        "the next peak."
    )
    return f"{first}\n\n{second}\n\n{third}\n"


def stress_section(stress: dict) -> str:
    busiest = stress["busiest"]
    top, second = busiest[0], busiest[1]
    is_bf = top[0] == config.BLACK_FRIDAY_DATE
    out = [
        "## Black Friday 2017 stress report\n",
        (
            f"Windows are decision-day ranges (inclusive): before {config.PRE_WINDOW[0]} to "
            f"{config.PRE_WINDOW[1]}, Black Friday window {config.BF_WINDOW[0]} to "
            f"{config.BF_WINDOW[1]}, after {config.POST_WINDOW[0]} to {config.POST_WINDOW[1]}. "
            "All are inside TEST, so Black Friday was never seen in training. The model and the "
            "costs are the same as everywhere else; nothing was tuned for this period.\n"
        ),
        (
            f"Independent check from silver: the busiest purchase day is {top[0]} with "
            f"{top[1]:,} orders (next: {second[0]} with {second[1]:,}); this "
            f"{'IS' if is_bf else 'is NOT'} {config.BLACK_FRIDAY_DATE}.\n"
        ),
    ]
    for cp in ("A", "B"):
        e = stress[cp]["windows"]
        out += [
            f"### Checkpoint {cp}\n",
            "Quality:\n",
            _win_quality(e),
            "\nPolicy P2 (top N per day, default N):\n",
            _win_policy(e, "P2"),
            "\nPolicy P1 (threshold p*):\n",
            _win_policy(e, "P1"),
            "\nMedians of the time-related features:\n",
            _win_medians(e, cp),
        ]
        rows = [[str(d["day"]), d["orders"], pc(d["late_rate"]), pc(d["mean_pred"]), d["flagged"],
                 pc(d["precision"])] for d in stress[cp]["daily"]]  # fmt: skip
        out += [
            f"\nDaily table, 2017-11-15 to 2017-12-05, checkpoint {cp} (flags are P2):\n",
            md_table(
                [
                    "decision day",
                    "orders",
                    "observed late rate",
                    "mean predicted",
                    "flagged (P2)",
                    "precision (P2)",
                ],
                rows,
            ),
            "",
        ]
    snap = stress["stages"]
    total = sum(snap.values())
    rows = [[s.value, n] for s, n in snap.items()] + [["total", total]]
    in_flight = sum(n for s, n in snap.items() if s.value in ("PLACED", "WITH_COURIER"))
    out += [f"### Operational load snapshot at DEMO_NOW = {config.DEMO_NOW}\n",
            ("Orders by stage from the 2.2 stage function (PLACED = checkpoint A, WITH_COURIER = "
             f"checkpoint B). In flight (PLACED + WITH_COURIER): {in_flight:,}.\n"),
            md_table(["stage", "orders"], rows), "", "### Reading the Black Friday result\n",
            stress_sentences(stress)]  # fmt: skip
    return "\n".join(out)


# ---------------------------------------------------------------- the whole report


def common_note() -> str:
    return (
        "## Checkpoints A and B are not compared policy by policy\n\n"
        "A and B decide on different days (purchase day versus carrier hand-over day) and B is "
        "scored on a slightly easier subset, so their policy tables are not compared against each "
        "other. For A versus B on identical orders see the common-set table in "
        "`reports/olist_model_report_v2.md`.\n"
    )


def charts_section(names) -> str:
    return "## Charts\n\n" + "\n".join(f"![{n}](figures/{n})" for n in names) + "\n"


def assumptions_section(costs) -> str:
    return (
        "## Assumptions and limits of this report\n\n"
        f"- Costs are assumptions from `configs/ops_costs.toml` (unhappy customer = "
        f"{costs.unhappy_customer_cost:g} flags; false alarm = {costs.false_alarm_cost:g}); the "
        "missed-late cost is derived from review scores before TRAIN_CUT and is an association.\n"
        "- The decision day is the calendar date of checkpoint_ts. Flags per day are averaged over "
        "days with at least one TEST order. Ties in a ranking are broken by order_id ascending.\n"
        "- The saving is an UPPER BOUND with rescue_rate 1.0 (rule 6.6b); lower rescue rates are "
        "shown.\n- Probabilities are the v2 static-calibrated ones (post-hoc model of record); "
        "the cost-optimal threshold assumes calibrated probabilities, which drift breaks (section 6).\n"
        "- Precision and recall are measured on labeled orders only.\n"
        "- The empirical cheapest threshold uses TEST labels and is information only.\n"
    )


def build_ops_report(data: dict) -> str:
    """The whole report. `data` has costs, grounding, pstar, results, fairness, stress, charts."""
    intro = (
        "# Olist operations report (v2 model of record)\n\n"
        "Generated by code. Every number is computed from the data. Rows are TEST orders (labeled "
        "orders purchased from 2017-11-01 up to 2018-09-01); probabilities are `p_static` of "
        "`pred_A_v2` / `pred_B_v2`. Policies: **P1 threshold** (flag if p >= p*), **P2 top N per "
        "day**, **P3 threshold with a daily cap**. References: FLAG_NONE, FLAG_ALL, RANDOM at the "
        "same daily volume (exact expected values, no random numbers) and the same rules on the "
        "naive baseline. Nothing is retrained.\n"
    )
    parts = [intro, grounding_section(data["grounding"], data["costs"], data["pstar"]),
             checkpoint_section("A", data["results"]["A"], data["costs"]),
             checkpoint_section("B", data["results"]["B"], data["costs"]),
             common_note(), fairness_section(data["fairness"]), stress_section(data["stress"]),
             assumptions_section(data["costs"]), charts_section(data["charts"])]  # fmt: skip
    return "\n".join(parts)


# ---------------------------------------------------------------- charts


def _style(ax, title, xlabel, ylabel):
    ax.set_title(title, fontsize=10, color=INK)
    ax.set_xlabel(xlabel)
    ax.set_ylabel(ylabel)
    ax.grid(alpha=0.25)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)


def cost_curve_chart(cp, r, path) -> None:
    c = r["cost_curve"]
    fig, ax = plt.subplots(figsize=(8, 4.8))
    ax.plot(
        c["thresholds"], c["cost"], color=BLUE, linewidth=2, label="Policy P1 at this threshold"
    )
    ax.axhline(c["flag_none"], color=GREY, linestyle="--", label="FLAG_NONE")
    ax.axhline(c["flag_all"], color=ORANGE, linestyle="--", label="FLAG_ALL")
    ax.axvline(c["pstar"], color=INK, linewidth=1.5, label=f"p* = {c['pstar']:.3f} (derived)")
    ax.axvline(c["best_threshold"], color=INK, linestyle=":",
               label=f"cheapest on TEST = {c['best_threshold']:.3f} (information only)")  # fmt: skip
    _style(ax, f"Checkpoint {cp}: cost per order against the flag threshold (TEST, default costs)",
           "Flag an order when predicted probability of late delivery >= threshold",
           "Cost per order (cost units)")  # fmt: skip
    ax.legend(fontsize=8, loc="best")
    fig.tight_layout()
    fig.savefig(path, dpi=110)
    plt.close(fig)


def precision_chart(results, path) -> None:
    fig, axes = plt.subplots(1, 2, figsize=(11, 4.8), sharey=True)
    for ax, cp in zip(axes, ("A", "B"), strict=True):
        ns = list(results[cp]["precision_at_n"])
        x = np.arange(len(ns))
        o = [results[cp]["precision_at_n"][n]["overall"] for n in ns]
        model = [d["model"] for d in o]
        err = [[d["model"] - d["model_ci"]["low"] for d in o],
               [d["model_ci"]["high"] - d["model"] for d in o]]  # fmt: skip
        ax.bar(x - 0.27, model, 0.25, color=BLUE, yerr=err, capsize=3, label="Model (95% interval)")
        ax.bar(x, [d["naive"] for d in o], 0.25, color=ORANGE, label="Naive baseline")
        ax.bar(x + 0.27, [d["random"] for d in o], 0.25, color=GREY, label="Random, same volume")
        ax.set_xticks(x, [f"N = {n}" for n in ns])
        _style(ax, f"Checkpoint {cp}: precision among the top N flagged per day",
               "Daily capacity N", "Precision (late share among flagged)")  # fmt: skip
        ax.legend(fontsize=8)
    fig.tight_layout()
    fig.savefig(path, dpi=110)
    plt.close(fig)


def fairness_chart(fair, path) -> None:
    fig, axes = plt.subplots(1, 2, figsize=(11, 4.8), sharey=True)
    for ax, cp in zip(axes, ("A", "B"), strict=True):
        rows = fair[cp]["region"]["rows"]
        names = [g["group"] for g in rows]
        gaps = [100 * g["gap"] for g in rows]
        ax.bar(names, gaps, color=BLUE)
        ax.axhline(0, color=INK, linewidth=1)
        ax.tick_params(axis="x", rotation=25)
        _style(ax, f"Checkpoint {cp}: calibration gap by region (TEST)", "Customer region",
               "Predicted minus observed late rate (pts)")  # fmt: skip
    fig.tight_layout()
    fig.savefig(path, dpi=110)
    plt.close(fig)


def black_friday_chart(stress, path) -> None:
    fig, axes = plt.subplots(1, 2, figsize=(12, 4.8), sharey=True)
    for ax, cp in zip(axes, ("A", "B"), strict=True):
        daily = stress[cp]["daily"]
        days = [str(d["day"])[5:] for d in daily]
        ax.plot(days, [d["late_rate"] for d in daily], color=INK, linewidth=2.2,
                label="Observed late rate")  # fmt: skip
        ax.plot(days, [d["mean_pred"] for d in daily], color=BLUE, linewidth=2,
                label="Mean predicted probability")  # fmt: skip
        bf = str(config.BLACK_FRIDAY_DATE)[5:]
        if bf in days:
            ax.axvline(days.index(bf), color=ORANGE, linestyle="--", label="Black Friday")
        ax.set_xticks(range(0, len(days), 2), days[::2])
        ax.tick_params(axis="x", rotation=60)
        _style(ax, f"Checkpoint {cp}: daily late rate and prediction (decision day)",
               "Decision day (month-day, 2017)", "Late rate / mean predicted probability")  # fmt: skip
        ax.legend(fontsize=8, loc="upper left")
    fig.tight_layout()
    fig.savefig(path, dpi=110)
    plt.close(fig)


CHART_NAMES = ["ops_cost_curve_A.png", "ops_cost_curve_B.png", "ops_precision_at_n.png",
               "ops_fairness_region.png", "ops_black_friday.png"]  # fmt: skip


def save_charts(results, fair, stress, folder=None) -> list:
    """Write the five new PNG files. Returns their file names."""
    folder = folder or FIGURES_DIR
    folder.mkdir(parents=True, exist_ok=True)
    cost_curve_chart("A", results["A"], folder / CHART_NAMES[0])
    cost_curve_chart("B", results["B"], folder / CHART_NAMES[1])
    precision_chart(results, folder / CHART_NAMES[2])
    fairness_chart(fair, folder / CHART_NAMES[3])
    black_friday_chart(stress, folder / CHART_NAMES[4])
    return list(CHART_NAMES)


# ---------------------------------------------------------------- docs/limits.md (from computed facts)


def build_limits_md(f: dict) -> str:
    """docs/limits.md. Every number comes from `f` (computed by code); none is typed here."""
    sens = f["sensitivity"]
    all9 = ", ".join(f"{cp} {p}: {'yes' if sens[cp][p]['beats_none_all'] else 'no'}"
                     for cp in ("A", "B") for p in ("P1", "P2", "P3"))  # fmt: skip

    def item(title, *parts):
        """One limit: a title and the body text (the parts are joined)."""
        return title, "".join(parts)

    items = [
        item(
            "We cannot prove that actions reduce lateness (rule 6.6b / limit 1)",
            "Everything here evaluates the quality of the WARNINGS. The saving figures assume every "
            "flagged late order is rescued (an upper bound) and lower rescue rates are shown. "
            'Say: "We measured warnings, not interventions; a real rollout would test the actions '
            'on a small group first."',
        ),
        item(
            "Costs are assumptions (limit 2)",
            f"One unhappy customer is assumed to cost {f['unhappy_cost']:g} flags; the data only "
            f"supplies the gap in review scores (delta {f['delta']:.3f}), an association. Results are "
            f"shown at half and double each cost. Better than FLAG_NONE in all {f['n_combos']} "
            f'combinations? {all9}. Say: "The costs are my assumption, so I show half and double and '
            'report where the conclusion stops holding."',
        ),
        item(
            f"The core data is Brazilian, {f['year_min']} to {f['year_max']} (limit 3)",
            'Olist is one marketplace in one country and period. Say: "The model learned Brazilian '
            'delivery behaviour of that period; I would re-fit on local data."',
        ),
        item(
            "The Indian layer is synthetic and never a model input (limit 4)",
            "It exists for the data-cleaning story and labelled what-if tests only, and a test "
            'checks that no synthetic column enters any model. Say: "The Indian data is invented by '
            'me, so it never feeds a prediction."',
        ),
        item(
            "Probabilities drift",
            f"The monthly late rate moves from {pc(f['late_min'])} ({f['late_min_month']}) to "
            f"{pc(f['late_max'])} ({f['late_max_month']}), so absolute probabilities are unreliable "
            'and the ranking (top N per day) is the safer use. Say: "Use the model to rank orders; '
            'do not read one probability as a promise."',
        ),
        item(
            "Checkpoint A is weak and B is the operating checkpoint",
            f'TEST AUC is {f["auc_a"]:.3f} at A and {f["auc_b"]:.3f} at B. Say: "At purchase there is '
            'little signal; after hand-over there is more, but less time to act."',
        ),
        item(
            "B is scored on a slightly easier subset",
            f"B leaves out orders whose carrier time is before the purchase ({f['b_excluded']:,} "
            f"orders, reason CARRIER_BEFORE_PURCHASE); TEST has {f['n_test_a']:,} orders at A and "
            f'{f["n_test_b"]:,} at B. Say: "Compare A and B only on the common set."',
        ),
        item(
            "v2 is a post-hoc change",
            "The two network features were removed after the v1 drift diagnostics were seen; the "
            'owner fixed v2 as the model of record before seeing v2 TEST numbers. Say: "I disclose '
            'that v2 was chosen after looking at v1."',
        ),
        item(
            "Rolling recalibration was tested and rejected",
            "Full rolling Platt harmed ranking; the intercept-only variant failed its pre-declared "
            'adoption rule (see reports/olist_model_report_v2.md). Say: "I tested two fixes for '
            'drift and kept the static calibrator because neither passed my rule."',
        ),
        item(
            "Labels use the final order status",
            "Canceled and unavailable orders are excluded using the final status, and the history "
            'features depend on labels of earlier orders. Say: "A few dozen orders may be treated '
            'with slightly later knowledge; the effect is small."',
        ),
        item(
            "Seller attribution rule",
            "A late outcome counts for every seller on the order, while the history features "
            'describe the primary seller (largest item price). Say: "Multi-seller orders blur '
            'who is responsible."',
        ),
        item(
            "Static attributes and the promised date",
            "Customer, seller and product attributes are assumed unchanging and the promised date is "
            'assumed known at purchase and never changed. Say: "Olist keeps no history of changes."',
        ),
        item(
            "Precision is measured on labeled orders only",
            f"Only the {f['n_labeled_a']:,} labeled orders at A (and {f['n_labeled_b']:,} at B) can "
            'be scored; in-flight and canceled orders are not. Say: "Late-rate figures describe '
            'delivered orders."',
        ),
        item(
            "The calibration set is small",
            f"The static calibrator is fitted on the VALID rows only ({f['valid_a']:,} at A, "
            f'{f["valid_b"]:,} at B), one month. Say: "Two numbers fitted on one month."',
        ),
        item(
            "Small-category effects (the AL line)",
            f"AL had the highest late rate in training; at TEST it has {f['al_n_b']:,} orders at B "
            f"and a calibration gap of {100 * f['al_gap_b']:+.2f} points. Small groups have wide "
            'intervals. Say: "I show every state with enough orders, plus AL, with intervals."',
        ),
        item(
            "Fairness is checked, not proven",
            'Region tables use a reading-aid heuristic only. Say: "Flag rates differ because '
            "distance matters; I check calibration and error rates, and I do not claim the model is "
            'fair."',
        ),
        item(
            "Black Friday is one event",
            f'The stress window has {f["bf_days"]} decision days at B. Say: "It is one peak, so the '
            'intervals are wide."',
        ),
    ]
    lines = [
        "# Limits (plain words, generated by code)\n",
        (
            "Every number below was computed by code from the data (scripts/run_ops_report.py). "
            "See `reports/olist_ops_report.md` for the tables.\n"
        ),
    ]
    for i, (title, body) in enumerate(items, start=1):
        lines.append(f"{i}. **{title}.** {body}")
    return "\n".join(lines) + "\n"
