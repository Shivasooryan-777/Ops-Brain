"""The model report (markdown) and the four charts (matplotlib, Agg backend).

Every number comes from the dictionaries built by evaluate.py and train_models.py.
"""

import matplotlib

matplotlib.use("Agg")  # draw into files, never into a window

import matplotlib.pyplot as plt

from opsbrain import config
from opsbrain.model import metrics
from opsbrain.olist.summary import md_table

FIGURES_DIR = config.REPORTS_DIR / "figures"


def f4(value, digits: int = 4) -> str:
    return "n/a" if value is None else f"{value:.{digits}f}"


# ---------------------------------------------------------------- charts


def _test_series(ev, column):
    t = ev[ev["role"] == "TEST"]
    return t[t[column].notna()]


def reliability_chart(ev, checkpoint: str, path) -> None:
    """TEST reliability curves for raw, static and rolling (rolling: 2017-12 onward)."""
    fig, ax = plt.subplots(figsize=(6.5, 6))
    top = 0.0
    for column, label in (("p_raw", "Raw model"), ("p_static", "Static calibrated (Platt)"),
                          ("p_rolling", "Rolling calibrated (2017-12 onward)")):  # fmt: skip
        t = _test_series(ev, column)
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
    ax.set_title(f"Checkpoint {checkpoint}: reliability on TEST (10 equal-frequency bins)")
    ax.legend(loc="upper left")
    ax.grid(alpha=0.3)
    fig.tight_layout()
    fig.savefig(path, dpi=110)
    plt.close(fig)


def monthly_chart(ev, checkpoint: str, path) -> None:
    """By purchase month: the observed late rate and the mean predicted probability."""
    t = ev[ev["role"] == "TEST"]
    month = t["purchase_ts"].dt.strftime("%Y-%m")
    g = t.assign(month=month).groupby("month")
    series = {
        "Observed late rate": g["is_late"].mean(),
        "Mean predicted: raw": g["p_raw"].mean(),
        "Mean predicted: static": g["p_static"].mean(),
        "Mean predicted: rolling": g["p_rolling"].mean(),
    }
    fig, ax = plt.subplots(figsize=(9, 5))
    for label, values in series.items():
        style = {"linewidth": 2.5, "color": "black"} if label.startswith("Observed") else {}
        ax.plot(values.index, values.values, marker="o", label=label, **style)
    ax.set_xlabel("Purchase month (TEST period)")
    ax.set_ylabel("Late rate / mean predicted probability")
    ax.set_title(f"Checkpoint {checkpoint}: observed versus predicted late rate by month")
    ax.tick_params(axis="x", rotation=45)
    ax.legend(loc="upper left")
    ax.grid(alpha=0.3)
    fig.tight_layout()
    fig.savefig(path, dpi=110)
    plt.close(fig)


def save_charts(evs: dict, folder=None) -> list:
    """Write the four PNG files. Returns their paths."""
    folder = folder or FIGURES_DIR
    folder.mkdir(parents=True, exist_ok=True)
    paths = []
    for checkpoint, ev in evs.items():
        p1, p2 = (
            folder / f"reliability_{checkpoint}.png",
            folder / f"monthly_calibration_{checkpoint}.png",
        )
        reliability_chart(ev, checkpoint, p1)
        monthly_chart(ev, checkpoint, p2)
        paths += [p1, p2]
    return paths


# ---------------------------------------------------------------- markdown


METRIC_HEADERS = ["predictor", "n", "ROC AUC", "PR AUC", "Brier", "log loss", "ECE", "cal. slope",
                  "cal. intercept"]  # fmt: skip


def metric_cells(name, m: dict) -> list:
    return [name, m["n"], f4(m["roc_auc"]), f4(m["pr_auc"]), f4(m["brier"]), f4(m["log_loss"]),
            f4(m["ece"]), f4(m["cal_slope"]), f4(m["cal_intercept"])]  # fmt: skip


def _overall_table(o: dict) -> str:
    rows = [metric_cells("naive baseline", o["baseline"]),
            metric_cells("constant TRAIN rate", o["constant"]),
            metric_cells("model RAW", o["raw"]),
            metric_cells("model STATIC-calibrated", o["static"])]  # fmt: skip
    return md_table(METRIC_HEADERS, rows)


def _checkpoint_section(cp: str, d: dict) -> str:
    out = [f"## Checkpoint {cp}\n"]
    r = d["train"]
    out.append(f"Trees chosen by early stopping on VALID: **{r['trees']}**. Static Platt calibrator "
               f"(fitted on VALID): intercept {f4(r['intercept'], 6)}, slope {f4(r['slope'], 6)}.\n")  # fmt: skip
    out.append("### TEST metrics\n")
    out.append(_overall_table(d["overall"]) + "\n")
    out.append(
        "### Static versus rolling calibration (TEST rows purchased 2017-12 onward, identical rows)\n"
    )
    rs = d["rolling"]
    rows = [metric_cells("model RAW", rs["raw"]), metric_cells("STATIC-calibrated", rs["static"]),
            metric_cells("ROLLING-calibrated", rs["rolling"])]  # fmt: skip
    out.append(md_table(METRIC_HEADERS, rows) + "\n")
    out.append("Months that fell back to the static calibrator (too few late or on-time orders "
               "in the 60-day window):\n")  # fmt: skip
    rows = [[m, x["n_late"], x["n_on_time"], f"{x['window_start']} to {x['window_end']}",
             "FALLBACK (static)" if x["fell_back"] else "rolling fitted"]
            for m, x in d["months"].items()]  # fmt: skip
    out.append(md_table(["month", "late in window", "on-time in window", "window [start, end)",
                         "result"], rows) + "\n")  # fmt: skip
    fell_back = [m for m, x in d["months"].items() if x["fell_back"]]
    out.append(
        "Months that fell back to the static calibrator: "
        + (", ".join(fell_back) if fell_back else "none")
        + ". (2017-11 always uses the static calibrator and is not in this table.)\n"
    )
    out.append("### FIT and VALID metrics (the train / valid / test gap)\n")
    rows = [metric_cells("FIT raw (in-sample for the model)", d["fit"]["raw"]),
            metric_cells("FIT static (in-sample for the model)", d["fit"]["static"]),
            metric_cells("VALID raw (in-sample for the calibrator)", d["valid"]["raw"]),
            metric_cells("VALID static (in-sample for the calibrator)", d["valid"]["static"]),
            metric_cells("TEST raw", d["overall"]["raw"]),
            metric_cells("TEST static", d["overall"]["static"])]  # fmt: skip
    out.append(md_table(METRIC_HEADERS, rows) + "\n")
    out.append("### Per purchase month (TEST)\n")
    rows = [[m["month"], m["n"], f4(m["observed"]), f4(m["mean_raw"]), f4(m["mean_static"]),
             f4(m["auc"]), f4(m["brier_raw"]), f4(m["brier_static"])] for m in d["months_table"]]  # fmt: skip
    out.append(md_table(["month", "n", "observed late rate", "mean predicted (raw)",
                         "mean predicted (static)", "AUC (raw)", "Brier (raw)", "Brier (static)"],
                        rows) + "\n")  # fmt: skip
    out.append("### By seller history size (TEST, seller_n_prior)\n")
    rows = [[b["bucket"], b["n"], f4(b["observed"]), f4(b["model_auc"]), f4(b["base_auc"]),
             f4(b["model_brier"]), f4(b["base_brier"])] for b in d["buckets"]]  # fmt: skip
    out.append(md_table(["seller history", "n", "observed late rate", "model AUC", "baseline AUC",
                         "model Brier (static)", "baseline Brier"], rows) + "\n")  # fmt: skip
    out.append("### Top 15 features by LightGBM gain\n")
    out.append("Importance is not causation.\n")
    rows = [[name, f"{gain:,.1f}"] for name, gain in d["top_features"]]
    out.append(md_table(["feature", "gain"], rows) + "\n")
    return "\n".join(out)


def _roles_section(roles: dict) -> str:
    out = ["## Roles and cross-check\n"]
    rows = []
    for cp, d in roles.items():
        c = d["counts"]
        ref = d["reference"]
        fit_ok = "MATCH" if ref and c["FIT"] == ref["TRAIN"] else "MISMATCH"
        tr_ok = "MATCH" if c["FIT"] + c["VALID"] == d["train_rows"] else "MISMATCH"
        rows.append([cp, c["FIT"], c["VALID"], c["TEST"], c["NEITHER"], sum(c.values()),
                     ref["TRAIN"] if ref else "n/a", fit_ok, d["train_rows"], tr_ok])  # fmt: skip
    out.append(md_table(["checkpoint", "FIT", "VALID", "TEST", "NEITHER", "total",
                         "2.1 table train_labeled (2017-10-01)", "FIT check", "frame TRAIN",
                         "FIT+VALID check"], rows) + "\n")  # fmt: skip
    return "\n".join(out)


def _common_section(common: dict, left: list) -> str:
    out = ["## A versus B on identical orders (common TEST set)\n",
           (f"{common['n']:,} TEST orders are in both frames. B is scored on a slightly easier "
           "subset of orders than A overall, so only this common set compares them fairly.\n")]  # fmt: skip
    rows = [metric_cells("A naive baseline", common["A"]["baseline"]),
            metric_cells("B naive baseline", common["B"]["baseline"]),
            metric_cells("A model RAW", common["A"]["raw"]),
            metric_cells("B model RAW", common["B"]["raw"]),
            metric_cells("A model STATIC", common["A"]["static"]),
            metric_cells("B model STATIC", common["B"]["static"]),
            metric_cells("A constant TRAIN rate", common["A"]["constant"]),
            metric_cells("B constant TRAIN rate", common["B"]["constant"])]  # fmt: skip
    out.append(md_table(METRIC_HEADERS, rows) + "\n")
    out.append("### Time left to act (common TEST set, days)\n")
    rows = [
        [x["feature"], x["n"], f4(x["p25"], 2), f4(x["median"], 2), f4(x["p75"], 2)] for x in left
    ]
    out.append(
        md_table(["feature", "n", "25th percentile", "median", "75th percentile"], rows) + "\n"
    )
    return "\n".join(out)


def build_model_report(data: dict) -> str:
    """The whole model report. `data` = {'roles', 'common', 'left', 'A', 'B'}."""
    intro = (
        "# Olist model report\n\n"
        "Generated by code. Every number is computed from the data. TEST rows were never used "
        "for any fitting or decision. Log loss clips probabilities to [0.001, 0.999]. ECE uses "
        f"{config.CALIBRATION_BINS} equal-frequency bins. Calibration slope and intercept come "
        "from a logistic regression of the outcome on the log-odds of the prediction (ideal: "
        "slope 1, intercept 0). The naive baseline and the constant predictor are from "
        "Session 2.2.\n"
    )
    parts = [intro, _roles_section(data["roles"])]
    parts.append(_common_section(data["common"], data["left"]))
    parts += [_checkpoint_section(cp, data[cp]) for cp in ("A", "B")]
    parts.append("## Charts\n\n"
                 + "\n".join(f"![{n}](figures/{n})" for n in data["charts"]) + "\n")  # fmt: skip
    return "\n".join(parts)
