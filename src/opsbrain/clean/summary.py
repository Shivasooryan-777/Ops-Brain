"""Write reports/legacy_pipeline_summary.md from the run_summary table (counts only)."""

from pathlib import Path

from opsbrain.store.db import get_connection


def _table(headers: list, rows: list) -> list:
    lines = ["| " + " | ".join(headers) + " |", "|" + "---|" * len(headers)]
    lines += ["| " + " | ".join(str(cell) for cell in row) + " |" for row in rows]
    return lines + [""]


def _source_section(title: str, prefix: str, counts: dict) -> list:
    lines = [f"## {title}", ""]
    lines += _table(
        ["measure", "rows"],
        [
            ["rows read", counts[f"{prefix}.rows_read"]],
            ["silver rows", counts[f"{prefix}.silver_rows"]],
            ["quarantine rows", counts[f"{prefix}.quarantine_rows"]],
            ["dropped duplicate rows", counts[f"{prefix}.dropped_rows"]],
        ],
    )
    quarantine = []
    for name, value in counts.items():
        if name.startswith(f"{prefix}.quarantine."):
            reason, detail = name[len(f"{prefix}.quarantine.") :].split(".", 1)
            quarantine.append([reason, detail, value])
    lines += ["Quarantine rows by reason and detail (the column that broke the rule):", ""]
    lines += _table(["reason", "detail", "rows"], quarantine)
    dropped = [
        [name[len(f"{prefix}.dropped.") :], value]
        for name, value in counts.items()
        if name.startswith(f"{prefix}.dropped.")
    ]
    lines += ["Dropped duplicates by kind:", ""]
    lines += _table(["kind", "rows"], dropped)
    return lines


def build_summary(silver_db_path) -> str:
    """Read run_summary and return the report text."""
    con = get_connection(silver_db_path, read_only=True)
    try:
        rows = con.execute("SELECT name, value FROM run_summary ORDER BY name").fetchall()
    finally:
        con.close()
    counts = dict(rows)

    lines = ["# LEGACY PIPELINE SUMMARY (all values computed)", ""]
    lines += _source_section("Source A: erp_order_lines.csv", "order_lines", counts)
    lines += _source_section("Source B: warehouse_dispatch.csv", "dispatch", counts)
    lines += ["## Sellers: erp_sellers.csv", ""]
    lines += _table(
        ["measure", "value"],
        [
            ["seller rows read", counts["sellers.rows"]],
            ["entities (after merging)", counts["sellers.entities"]],
            ["auto-merge pairs", counts["sellers.auto_merge_pairs"]],
            ["pairs on the human review list", counts["sellers.review_pairs"]],
        ],
    )
    lines += ["Review pairs by reason:", ""]
    review = [
        [name[len("sellers.review.") :], value]
        for name, value in counts.items()
        if name.startswith("sellers.review.")
    ]
    lines += _table(["reason", "pairs"], review)
    return "\n".join(lines)


def write_summary(silver_db_path, out_path) -> None:
    """Write the summary report file."""
    Path(out_path).write_text(build_summary(silver_db_path), encoding="utf-8")
