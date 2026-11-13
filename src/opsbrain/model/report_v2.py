"""The v2 report (markdown) and the six v2 charts. Every number comes from code in this session."""

import matplotlib

matplotlib.use("Agg")  # draw into files, never into a window

import matplotlib.pyplot as plt

from opsbrain import config
from opsbrain.model import metrics
from opsbrain.model.report import FIGURES_DIR, METRIC_HEADERS, f4, metric_cells
from opsbrain.olist.summary import md_table

# ---------------------------------------------------------------- charts


def _test(ev):
    return ev[ev["role"] == "TEST"]


def reliability_chart(ev, checkpoint: str, path) -> None:
    """TEST reliability: v2 raw, v2 static and v2 R2 (2017-12 onward)."""
    fig, ax = plt.subplots(figsize=(6.5, 6))
    top = 0.0
    series = (("p_raw", "v2 raw"), ("p_static", "v2 static (Platt)"),
              ("p_r2", "v2 R2, intercept-only rolling (2017-12 onward)"))  # fmt: skip
    for column, label in series:
        t = _test(ev)
        t = t[t[column].notna()]
        table = metrics.reliability_table(t["is_late"], t[column], config.CALIBRATION_BINS)
        x = [r["mean_pred"] for r in table]
        y = [r["observed"] for r in table]
        top = max(top, max(x), max(y))
        ax.plot(x, y, marker="o", label=label)
    top = min(1.0, top * 1.1)
    ax.plot([0, top], [0, top], color="black", linestyle="--", label="Perfect calibration")
    ax.set_xlim(0, top)
    ax.set_ylim(0, top)
    ax.set_xlabel("Mean predicted probability of late delivery (per bin)")
    ax.set_ylabel("Observed late rate (per bin)")
    ax.set_title(f"v2 checkpoint {checkpoint}: reliability on TEST (10 equal-frequency bins)")
    ax.legend(loc="upper left", fontsize=8)
    ax.grid(alpha=0.3)
    fig.tight_layout()
    fig.savefig(path, dpi=110)
    plt.close(fig)


def monthly_chart(ev, checkpoint: str, path) -> None:
    """By purchase month: observed late rate and mean predicted probability (raw, static, R2)."""
    t = _test(ev)
    g = t.assign(month=t["purchase_ts"].dt.strftime("%Y-%m")).groupby("month")
    series = {
        "Observed late rate": g["is_late"].mean(),
        "Mean predicted: v2 raw": g["p_raw"].mean(),
        "Mean predicted: v2 static": g["p_static"].mean(),
        "Mean predicted: v2 R2": g["p_r2"].mean(),
    }
    fig, ax = plt.subplots(figsize=(9, 5))
    for label, values in series.items():
        style = {"linewidth": 2.5, "color": "black"} if label.startswith("Observed") else {}
        ax.plot(values.index, values.values, marker="o", label=label, **style)
    ax.set_xlabel("Purchase month (TEST period)")
    ax.set_ylabel("Late rate / mean predicted probability")
    ax.set_title(f"v2 checkpoint {checkpoint}: observed versus predicted late rate by month")
    ax.tick_params(axis="x", rotation=45)
    ax.legend(loc="upper left")
    ax.grid(alpha=0.3)
    fig.tight_layout()
    fig.savefig(path, dpi=110)
    plt.close(fig)


def auc_chart(month_rows: list, checkpoint: str, path) -> None:
    """Per-month AUC for the naive baseline, v1 and v2."""
    months = [r["month"] for r in month_rows]
    fig, ax = plt.subplots(figsize=(9, 5))
    ax.plot(months, [r["auc_base"] for r in month_rows], marker="o", label="Naive baseline")
    ax.plot(months, [r["auc_v1"] for r in month_rows], marker="o", label="v1 model")
    ax.plot(months, [r["auc_v2"] for r in month_rows], marker="o", label="v2 model")
    ax.axhline(0.5, color="gray", linestyle=":", label="No skill (0.5)")
    ax.set_xlabel("Purchase month (TEST period)")
    ax.set_ylabel("ROC AUC within the month")
    ax.set_title(f"Checkpoint {checkpoint}: AUC by month, baseline versus v1 versus v2")
    ax.tick_params(axis="x", rotation=45)
    ax.legend(loc="best")
    ax.grid(alpha=0.3)
    fig.tight_layout()
    fig.savefig(path, dpi=110)
    plt.close(fig)


def save_charts(evs: dict, month_rows: dict, folder=None) -> list:
    """Write the six v2 PNG files (new files; the v1 charts are never touched)."""
    folder = folder or FIGURES_DIR
    folder.mkdir(parents=True, exist_ok=True)
    paths = []
    for cp, ev in evs.items():
        rel = folder / f"v2_reliability_{cp}.png"
        mon = folder / f"v2_monthly_calibration_{cp}.png"
        auc = folder / f"v2_auc_by_month_{cp}.png"
        reliability_chart(ev, cp, rel)
        monthly_chart(ev, cp, mon)
        auc_chart(month_rows[cp], cp, auc)
        paths += [rel, mon, auc]
    return paths


# ---------------------------------------------------------------- markdown


def _side_by_side(cp, d) -> str:
    aucs, o = d["role_aucs"], d["overall"]
    rows = []
    for role in ("FIT", "VALID", "TEST"):
        rows.append([f"{role} AUC", f4(aucs[role]["v1"]), f4(aucs[role]["v2"])])
    rows.append(["trees chosen", d["trees_v1"], d["trees_v2"]])
    for key, label in (("brier", "Brier"), ("log_loss", "log loss"), ("ece", "ECE")):
        rows.append([f"TEST {label}, raw", f4(o["v1_raw"][key]), f4(o["v2_raw"][key])])
        rows.append([f"TEST {label}, static", f4(o["v1_static"][key]), f4(o["v2_static"][key])])
    return md_table([f"checkpoint {cp}", "v1", "v2"], rows)


def _overall_table(o: dict) -> str:
    rows = [metric_cells("naive baseline", o["baseline"]),
            metric_cells("constant TRAIN rate", o["constant"]),
            metric_cells("v1 raw", o["v1_raw"]), metric_cells("v1 static", o["v1_static"]),
            metric_cells("v2 raw", o["v2_raw"]), metric_cells("v2 static", o["v2_static"])]  # fmt: skip
    return md_table(METRIC_HEADERS, rows)


def _r1_table(rows: list) -> str:
    body = [[r["month"], r["window_rows"], r["window_positives"], f4(r["window_late_rate"]),
             f4(r["month_late_rate"]), f4(r["intercept"]), f4(r["slope"]),
             "FALLBACK" if r["fell_back"] else "fitted", r["flag"] or "-",
             f4(r["auc_raw"]), f4(r["auc_rolling"])] for r in rows]  # fmt: skip
    headers = ["month", "window rows", "window positives", "window late rate",
               "month late rate", "intercept", "slope", "result", "flag",
               "month AUC raw", "month AUC rolling"]  # fmt: skip
    return md_table(headers, body)


def _r1_section(r1: dict) -> str:
    out = ["## R1: why full rolling Platt recalibration did badly (diagnostics)\n",
           ("Window rule exactly as in 2.3: 60 days, never before TRAIN_CUT, only labels delivered "
           "before the month starts, rows with role TEST or NEITHER. For v1 the raw score is the "
           "logit of the stored p_raw clipped to [0.001, 0.999]; for v2 it is the model's raw "
           "log-odds. A slope of zero or below would REVERSE the ranking inside that month.\n")]  # fmt: skip
    for (variant, cp), rows in r1.items():
        out.append(f"### {variant} checkpoint {cp}\n")
        out.append(_r1_table(rows) + "\n")
        bad = [r["month"] for r in rows if r["flag"]]
        if bad:
            out.append(f"Months with SLOPE_NOT_POSITIVE: {', '.join(bad)} (the ranking inside "
                       "those months is reversed by the calibrator).\n")  # fmt: skip
        else:
            out.append("No month had a non-positive slope, so no month reversed the ranking "
                       "inside the month.\n")  # fmt: skip
    return "\n".join(out)


def _r2_section(d: dict) -> str:
    out = ["## R2: intercept-only rolling recalibration (the one declared variant)\n",
           ("Calibrated log-odds = a_m + s x raw score, where s is the static Platt slope of the "
           "model card and only the intercept a_m is re-estimated each month on the window rows "
           "(Newton iteration, tolerance 1e-10). Same window rule and fallback as before; "
           "2017-11 uses the static calibrator.\n")]  # fmt: skip
    for cp in ("A", "B"):
        r = d[cp]
        rows = [[m, x["n_late"], x["n_on_time"], f4(x["platt"].intercept, 4),
                 f4(x["platt"].slope, 4), "FALLBACK (static)" if x["fell_back"] else "fitted"]
                for m, x in r["months"].items()]  # fmt: skip
        out.append(f"### Checkpoint {cp}: monthly calibrators\n")
        out.append(md_table(["month", "late in window", "on-time in window", "intercept a_m",
                             "slope s", "result"], rows) + "\n")  # fmt: skip
        fb = [m for m, x in r["months"].items() if x["fell_back"]]
        out.append("Months that fell back to the static calibrator: "
                   + (", ".join(fb) if fb else "none") + ".\n")  # fmt: skip
        out.append(f"### Checkpoint {cp}: v2 static versus R2 (TEST rows from 2017-12, "
                   f"{r['comparison']['n']:,} identical rows)\n")  # fmt: skip
        rows = [metric_cells("v2 raw", r["comparison"]["raw"]),
                metric_cells("v2 static", r["comparison"]["static"]),
                metric_cells("v2 R2", r["comparison"]["r2"])]  # fmt: skip
        out.append(md_table(METRIC_HEADERS, rows) + "\n")
    out.append("### Adoption verdict (rule fixed before any v2 TEST result was seen)\n")
    out.append("R2 is adopted ONLY IF, for BOTH checkpoints, ECE(R2) < ECE(static) AND log "
               "loss(R2) < log loss(static) AND AUC(R2) >= AUC(static) - 0.005.\n")  # fmt: skip
    v = d["verdict"]
    rows = []
    for cp in ("A", "B"):
        c = v[cp]
        rows.append([cp, f4(c["static"]["ece"]), f4(c["r2"]["ece"]),
                     "yes" if c["ece_better"] else "NO",
                     f4(c["static"]["log_loss"]), f4(c["r2"]["log_loss"]),
                     "yes" if c["log_loss_better"] else "NO",
                     f4(c["static"]["auc"]), f4(c["r2"]["auc"]),
                     "yes" if c["auc_ok"] else "NO"])  # fmt: skip
    out.append(md_table(["checkpoint", "ECE static", "ECE R2", "R2 better", "log loss static",
                         "log loss R2", "R2 better", "AUC static", "AUC R2",
                         "within 0.005"], rows) + "\n")  # fmt: skip
    out.append(f"**Verdict: R2 is {'ADOPTED' if v['adopt'] else 'NOT adopted'}.** "
               + ("The static calibrator stays for Session 2.4." if not v["adopt"]
                  else "R2 is used for Session 2.4.") + "\n")  # fmt: skip
    return "\n".join(out)


def _cp_section(cp: str, d: dict) -> str:
    out = [f"## Checkpoint {cp}\n", "### v1 versus v2 side by side\n", _side_by_side(cp, d) + "\n",
           "### TEST metrics\n", _overall_table(d["overall"]) + "\n"]  # fmt: skip
    out.append("### Per purchase month (TEST)\n")
    rows = [[m["month"], m["n"], f4(m["observed"]), f4(m["mean_raw"]), f4(m["mean_static"]),
             f4(m["mean_r2"]), f4(m["auc_v2"]), f4(m["brier_raw"]), f4(m["brier_static"]),
             f4(m["auc_v1"]), f4(m["auc_base"])] for m in d["months_table"]]  # fmt: skip
    out.append(md_table(["month", "n", "observed late rate", "mean pred. raw", "mean pred. static",
                         "mean pred. R2", "v2 AUC", "v2 Brier raw", "v2 Brier static", "v1 AUC",
                         "baseline AUC"], rows) + "\n")  # fmt: skip
    out.append("### By seller history size (TEST, seller_n_prior)\n")
    rows = [[b["bucket"], b["n"], f4(b["observed"]), f4(b["auc_v2"]), f4(b["auc_v1"]),
             f4(b["auc_base"]), f4(b["brier_v2"])] for b in d["buckets"]]  # fmt: skip
    out.append(md_table(["seller history", "n", "observed late rate", "v2 AUC", "v1 AUC",
                         "baseline AUC", "v2 Brier (static)"], rows) + "\n")  # fmt: skip
    out.append("### Top 15 v2 features by LightGBM gain\n\nImportance is not causation.\n")
    out.append(
        md_table(["feature", "gain"], [[n, f"{g:,.1f}"] for n, g in d["top_features"]]) + "\n"
    )
    return "\n".join(out)


def _common_section(common: dict) -> str:
    rows = []
    for cp in ("A", "B"):
        rows.append(metric_cells(f"{cp} naive baseline", common[cp]["baseline"]))
        rows.append(metric_cells(f"{cp} constant TRAIN rate", common[cp]["constant"]))
        rows.append(metric_cells(f"{cp} v2 raw", common[cp]["raw"]))
        rows.append(metric_cells(f"{cp} v2 static", common[cp]["static"]))
    return (
        "## v2: A versus B on identical orders (common TEST set)\n\n"
        f"{common['n']:,} TEST orders are in both frames. The time-left-to-act table is "
        "unchanged: see reports/olist_model_report.md.\n\n"
        + md_table(METRIC_HEADERS, rows) + "\n"
    )  # fmt: skip


def _sentences(data: dict) -> str:
    out = ["## Plain-language answers\n"]
    for cp in ("A", "B"):
        d = data[cp]
        a = d["role_aucs"]
        gap1 = a["FIT"]["v1"] - a["TEST"]["v1"]
        gap2 = a["FIT"]["v2"] - a["TEST"]["v2"]
        verb = "shrank" if gap2 < gap1 else "did not shrink"
        out.append(f"- Checkpoint {cp}: the FIT-to-TEST AUC gap {verb} "
                   f"(v1 {gap1:.4f}, v2 {gap2:.4f}).")  # fmt: skip
    rows = data["A"]["months_table"]
    better = sum(1 for r in rows if r["auc_v2"] > r["auc_v1"])
    out.append(f"- Per-month AUC at checkpoint A: v2 is higher than v1 in {better} of "
               f"{len(rows)} TEST months.")  # fmt: skip
    return "\n".join(out) + "\n"


LIMITS = """## What this does and does not show

- **v2 is a post-hoc change.** It was made after the v1 drift diagnostics were seen (the two
  network features shifted massively between FIT and TEST). The owner decided, before any v2
  test result was seen, that v2 is the model of record whatever its TEST numbers are. v1 results
  stay in the reports for comparison.
- **TEST was used for evaluation only, plus the single adoption decision** for experiment R2. No
  tree count, parameter, window or feature subset was chosen with TEST rows.
- **Absolute probabilities are still unreliable during drift.** The late rate moves a lot from
  month to month; a calibrator fitted on earlier months cannot follow it. Use the scores mainly
  to rank orders, and treat the probability values with care.
- Removing the network features does not remove all drift: the seller history features also
  change as the marketplace grows.
- Importance is not causation.
"""


def build_v2_report(data: dict) -> str:
    """The whole v2 report. `data` has keys A, B, common, r1, r2, charts."""
    intro = (
        "# Olist model report: variant v2 (no network features)\n\n"
        "Generated by code. Every number is computed from the data. **v2 is a POST-HOC change, "
        "made after the v1 drift diagnostics were seen**: the two marketplace-wide features "
        "network_recent_n_30d and network_recent_late_rate_30d are removed from the model inputs "
        "(nothing else). v2 is the model of record by owner decision. Same roles, same fixed "
        "LightGBM parameters, same early stopping, same Platt calibration, same seed. Log loss "
        "clips probabilities to [0.001, 0.999]; ECE uses 10 equal-frequency bins.\n"
    )
    parts = [intro, _cp_section("A", data["A"]), _cp_section("B", data["B"]),
             _common_section(data["common"]), _r1_section(data["r1"]), _r2_section(data["r2"]),
             _sentences(data), LIMITS,
             "## Charts\n\n" + "\n".join(f"![{n}](figures/{n})" for n in data["charts"]) + "\n"]  # fmt: skip
    return "\n".join(parts)
