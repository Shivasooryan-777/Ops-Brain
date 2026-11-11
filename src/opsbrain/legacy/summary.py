"""Write reports/legacy_generation_summary.md from the counts returned by generate_all."""

from pathlib import Path


def _table(headers, rows):
    lines = ["| " + " | ".join(headers) + " |", "|" + "---|" * len(headers)]
    lines += ["| " + " | ".join(str(v) for v in r) + " |" for r in rows]
    return lines + [""]


def build_summary(c: dict) -> str:
    """The summary text. Every value comes from the counts dict."""
    lines = ["# LEGACY LAYER GENERATION SUMMARY (all values computed)", ""]
    lines += ["## Rows per export file", ""]
    lines += _table(["file", "rows"], list(c["rows_per_file"].items()))

    for title, key in (("Source A: erp_order_lines.csv", "source_a"),
                       ("Source B: warehouse_dispatch.csv", "source_b")):  # fmt: skip
        s = c[key]
        lines += [f"## {title}", ""]
        lines += _table(
            ["measure", "value"],
            [["base rows", s["base_rows"]], ["extra (duplicate) rows", s["extra_rows"]],
             ["total rows", s["total_rows"]]],
        )  # fmt: skip
        lines += ["Rows per fault code:", ""]
        lines += _table(["fault code", "rows"], list(s["faults"].items()))
        lines += ["Rows per duplicate kind:", ""]
        lines += _table(["duplicate kind", "rows"], list(s["duplicates"].items()))

    sel = c["sellers"]
    lines += ["## Sellers: erp_sellers.csv", ""]
    lines += _table(
        ["measure", "value"],
        [["real sellers", sel["sellers"]], ["rows", sel["rows"]],
         ["extra (variant) rows", sel["extra_rows"]],
         ["variant sellers with two extra rows", sel["variant_entities_with_two_rows"]],
         ["seller codes never used by any order line", sel["codes_never_used"]]],
    )  # fmt: skip
    lines += ["Sellers per scenario (a trap pair counts as two sellers):", ""]
    lines += _table(["scenario", "sellers"], list(sel["entities_by_scenario"].items()))
    lines += ["Name similarity (0 to 100; one value per variant row or per trap pair):", ""]
    lines += _table(
        ["scenario", "minimum", "median", "maximum"],
        [[s, *v] for s, v in sorted(sel["similarity"].items())],
    )

    lines += ["## Settings used", ""]
    lines += _table(
        ["setting", "value"],
        [["BRL_TO_INR", c["fx_rate"]], ["Source A date format", c["date_format_a"]],
         ["Source B date format", c["date_format_b"]], ["seed", c["seed"]]],
    )  # fmt: skip
    return "\n".join(lines) + "\n"


def write_summary(counts: dict, path) -> str:
    """Write the summary file and return its path."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(build_summary(counts), encoding="utf-8", newline="\n")
    return str(path)
