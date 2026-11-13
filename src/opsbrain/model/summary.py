"""The feature summary report. Every number is computed by SQL or code from the data.

`con` is a connection to the features database with silver attached as `silver`.
`candidates_path` is the Session 2.1 report that holds the candidate cut table.
"""

from pathlib import Path

from opsbrain import config
from opsbrain.clock import PretendClock
from opsbrain.model import frames
from opsbrain.model.features import EXCLUSION_REASONS_A, EXCLUSION_REASONS_B
from opsbrain.model.settings import FEATURES_BY_CHECKPOINT, numeric_features
from opsbrain.olist.summary import md_table, pct
from opsbrain.ontology.links import make_shipment, order_from_row
from opsbrain.ontology.stages import OrderStage, stage_of


def _one(con, sql, params=None):
    return con.execute(sql, params or []).fetchone()[0]


def _num(value) -> str:
    if value is None:
        return "n/a"
    return f"{value:,}" if isinstance(value, int) else f"{value:,.4f}"


# ---------------------------------------------------------------- sections


def _identity_section(con) -> str:
    silver_orders = _one(con, "SELECT COUNT(*) FROM silver.orders")
    rows = []
    for checkpoint, reasons in (("A", EXCLUSION_REASONS_A), ("B", EXCLUSION_REASONS_B)):
        feature_rows = _one(con, f"SELECT COUNT(*) FROM features_{checkpoint}")
        by_reason = [
            _one(
                con,
                "SELECT COUNT(*) FROM feature_exclusions WHERE checkpoint = ? AND reason_code = ?",
                [checkpoint, r],
            )
            for r in reasons
        ]
        total_excluded = _one(
            con, "SELECT COUNT(*) FROM feature_exclusions WHERE checkpoint = ?", [checkpoint]
        )
        holds = "yes" if silver_orders == feature_rows + total_excluded else "NO"
        rows.append([checkpoint, silver_orders, feature_rows, total_excluded, holds])
        rows[-1] += [str(dict(zip(reasons, by_reason, strict=True)))]
    headers = ["checkpoint", "silver orders", "feature rows", "exclusion rows",
               "identity holds", "exclusions per reason"]  # fmt: skip
    return (
        "## 1. Identity: silver orders = feature rows + exclusions\n\n"
        + md_table(headers, rows)
        + "\n"
    )


def _null_section(con) -> str:
    out = ["## 2. Null count per feature\n"]
    for checkpoint, features in FEATURES_BY_CHECKPOINT.items():
        total = _one(con, f"SELECT COUNT(*) FROM features_{checkpoint}")
        counts = ", ".join(f"COUNT(*) FILTER (WHERE {f} IS NULL)" for f in features)
        values = con.execute(f"SELECT {counts} FROM features_{checkpoint}").fetchone()
        rows = [[f, n, pct(n, total)] for f, n in zip(features, values, strict=True)]
        out.append(f"### Checkpoint {checkpoint} ({total:,} rows)\n")
        out.append(md_table(["feature", "nulls", "share"], rows) + "\n")
    return "\n".join(out)


def _numeric_section(con) -> str:
    out = ["## 3. Min, median and max of the numeric features\n"]
    for checkpoint in ("A", "B"):
        rows = []
        for f in numeric_features(checkpoint):
            lo, med, hi = con.execute(
                f"SELECT MIN({f}), median({f}), MAX({f}) FROM features_{checkpoint}"
            ).fetchone()
            rows.append([f, _num(lo), _num(med), _num(hi)])
        out.append(f"### Checkpoint {checkpoint}\n")
        out.append(md_table(["feature", "min", "median", "max"], rows) + "\n")
    return "\n".join(out)


def _facts_section(con) -> str:
    multi = _one(con, "SELECT COUNT(*) FROM features_A WHERE n_sellers > 1")
    total_a = _one(con, "SELECT COUNT(*) FROM features_A")
    approval_late = _one(
        con,
        "SELECT COUNT(*) FROM features_B f JOIN silver.orders o ON o.order_id = f.order_id "
        "WHERE o.order_approved_at > o.order_delivered_carrier_date",
    )
    approval_null = _one(con, "SELECT COUNT(*) FROM features_B WHERE approval_delay_hours IS NULL")
    no_approval = _one(
        con,
        "SELECT COUNT(*) FROM features_B f JOIN silver.orders o ON o.order_id = f.order_id "
        "WHERE o.order_approved_at IS NULL",
    )
    new_sellers_a = _one(con, "SELECT COUNT(*) FROM features_A WHERE NOT seller_has_history")
    new_sellers_b = _one(con, "SELECT COUNT(*) FROM features_B WHERE NOT seller_has_history")
    total_b = _one(con, "SELECT COUNT(*) FROM features_B")
    unknown = _one(con, "SELECT COUNT(*) FROM features_A WHERE main_category = 'unknown'")
    return (
        "## 4. Other facts\n\n"
        f"- Multi-seller orders (n_sellers > 1) in features_A: {multi:,} ({pct(multi, total_a)})\n"
        f"- Checkpoint B rows where order_approved_at is later than the carrier time "
        f"(approval_delay_hours set to NULL): {approval_late:,}\n"
        f"- Checkpoint B rows with NULL approval_delay_hours: {approval_null:,} "
        f"(of which approval missing in silver: {no_approval:,})\n"
        f"- Rows with no seller history (new sellers): A {new_sellers_a:,} ({pct(new_sellers_a, total_a)}), "
        f"B {new_sellers_b:,} ({pct(new_sellers_b, total_b)})\n"
        f"- Orders whose main_category is 'unknown': {unknown:,}\n"
    )


def _centroid_section(con) -> str:
    n_zip = _one(con, "SELECT COUNT(*) FROM zip_centroid")
    total, cust, sell, both, dist = con.execute(
        """
        SELECT COUNT(*), COUNT(cz.zip_prefix), COUNT(sz.zip_prefix),
               COUNT(*) FILTER (WHERE cz.zip_prefix IS NOT NULL AND sz.zip_prefix IS NOT NULL),
               COUNT(f.distance_km)
        FROM features_A f
        JOIN silver.orders o ON o.order_id = f.order_id
        LEFT JOIN silver.customers c ON c.customer_id = o.customer_id
        LEFT JOIN zip_centroid cz ON cz.zip_prefix = c.customer_zip_code_prefix
        LEFT JOIN silver.sellers s ON s.seller_id = f.primary_seller_id
        LEFT JOIN zip_centroid sz ON sz.zip_prefix = s.seller_zip_code_prefix
        """
    ).fetchone()
    cz_total, cz_hit = con.execute(
        "SELECT COUNT(DISTINCT c.customer_zip_code_prefix), COUNT(DISTINCT z.zip_prefix) "
        "FROM silver.customers c LEFT JOIN zip_centroid z ON z.zip_prefix = c.customer_zip_code_prefix"
    ).fetchone()
    sz_total, sz_hit = con.execute(
        "SELECT COUNT(DISTINCT s.seller_zip_code_prefix), COUNT(DISTINCT z.zip_prefix) "
        "FROM silver.sellers s LEFT JOIN zip_centroid z ON z.zip_prefix = s.seller_zip_code_prefix"
    ).fetchone()
    rows = [
        ["orders (features_A) with a customer centroid", cust, pct(cust, total)],
        ["orders (features_A) with a primary-seller centroid", sell, pct(sell, total)],
        ["orders with both (distance_km can be computed)", both, pct(both, total)],
        ["orders with a non-NULL distance_km", dist, pct(dist, total)],
        ["distinct customer zip prefixes with a centroid", cz_hit, pct(cz_hit, cz_total)],
        ["distinct seller zip prefixes with a centroid", sz_hit, pct(sz_hit, sz_total)],
    ]
    return (
        "## 5. Zip centroid coverage\n\n"
        f"zip_centroid has {n_zip:,} zip prefixes (median latitude and longitude of the valid "
        "silver geolocation rows).\n\n" + md_table(["measure", "count", "share"], rows) + "\n"
    )


def read_candidate_row(path, cut_label: str) -> dict | None:
    """Read train_labeled, straddle and test_labeled of one cut date from the 2.1 report."""
    path = Path(path)
    if not path.is_file():
        return None
    for line in path.read_text(encoding="utf-8").splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if cells and cells[0] == cut_label and len(cells) >= 7:
            as_int = lambda s: int(s.replace(",", ""))
            return {
                "TRAIN": as_int(cells[1]),
                "NEITHER": as_int(cells[3]),
                "TEST": as_int(cells[5]),
            }
    return None


def _frame_section(con, candidates_path) -> str:
    counts_a = frames.split_counts(con, "A")
    counts_b = frames.split_counts(con, "B")
    rows = [[s, counts_a[s], counts_b[s]] for s in frames.SPLITS]
    rows.append(["total", sum(counts_a.values()), sum(counts_b.values())])
    out = [
        "## 6. Frames and split\n",
        f"TRAIN_CUT = {config.TRAIN_CUT}, TEST_END_EXCLUSIVE = {config.TEST_END_EXCLUSIVE}.\n",
        md_table(["split", "frame_A", "frame_B"], rows),
        "",
        "### Cross-check against reports/olist_split_candidates.md\n",
    ]
    cut_label = config.TRAIN_CUT.strftime("%Y-%m-%d")
    reference = read_candidate_row(candidates_path, cut_label)
    if reference is None:
        out.append(f"The {cut_label} row of the 2.1 candidate table could not be read.\n")
    else:
        cross = [
            [s, counts_a[s], reference[s], "MATCH" if counts_a[s] == reference[s] else "MISMATCH"]
            for s in frames.SPLITS
        ]
        out.append(md_table(["split", "frame_A", f"2.1 table ({cut_label} row)", "result"], cross))
        out.append(
            "\n(2.1 columns used: train_labeled -> TRAIN, 'purchased before cut, delivered after' "
            "-> NEITHER, test_labeled -> TEST.)\n"
        )
        diff = [s for s in frames.SPLITS if counts_a[s] != reference[s]]
        if diff:
            out.append(
                "Difference to explain (all numbers above come from code): "
                + ", ".join(diff)
                + ".\n"
            )
    labeled = _one(con, "SELECT COUNT(*) FROM silver.order_label WHERE label_status = 'LABELED'")
    labeled_no_b = _one(
        con,
        "SELECT COUNT(*) FROM silver.order_label l WHERE l.label_status = 'LABELED' AND NOT EXISTS "
        "(SELECT 1 FROM frame_B b WHERE b.order_id = l.order_id)",
    )
    by_reason = con.execute(
        "SELECT e.reason_code, COUNT(*) FROM silver.order_label l "
        "JOIN feature_exclusions e ON e.order_id = l.order_id AND e.checkpoint = 'B' "
        "WHERE l.label_status = 'LABELED' GROUP BY 1 ORDER BY 1"
    ).fetchall()
    out.append(
        f"Labeled orders: {labeled:,}. Labeled orders missing from frame_B (excluded at "
        f"checkpoint B): {labeled_no_b:,}; by reason: {dict(by_reason)}.\n"
    )
    return "\n".join(out)


def _history_share_section(con) -> str:
    rows = []
    for checkpoint in ("A", "B"):
        for split in frames.SPLITS:
            n, with_history = con.execute(
                f"SELECT COUNT(*), COUNT(*) FILTER (WHERE seller_has_history) "
                f"FROM frame_{checkpoint} WHERE split = ?",
                [split],
            ).fetchone()
            rows.append([checkpoint, split, n, with_history, pct(with_history, n)])
    return (
        "## 7. seller_has_history share per split\n\n"
        + md_table(["checkpoint", "split", "rows", "with history", "share"], rows)
        + "\n"
    )


def stage_counts(con, now) -> dict:
    """How many silver orders are in each OrderStage at the pretend `now` (a demo only)."""
    rows = con.execute(
        "SELECT order_id, customer_id, order_status, order_purchase_timestamp, order_approved_at, "
        "order_estimated_delivery_date, order_delivered_carrier_date, "
        "order_delivered_customer_date FROM silver.orders"
    ).fetchall()
    clock = PretendClock(now)
    counts = {stage: 0 for stage in OrderStage}
    for row in rows:
        order = order_from_row(row[:6])
        shipment = make_shipment(row[0], row[6], row[7], row[3])
        counts[stage_of(order, shipment, clock)] += 1
    return counts


def _stage_section(con) -> str:
    counts = stage_counts(con, config.DEMO_NOW)
    total = sum(counts.values())
    rows = [[stage.value, n, pct(n, total)] for stage, n in counts.items()]
    rows.append(["total", total, "100.00%"])
    return (
        f"## 8. Stage demo at DEMO_NOW = {config.DEMO_NOW}\n\n"
        "Computed with ontology stage_of and PretendClock over all silver orders. A demo only: "
        "no action is taken. An order purchased after now is NOT_YET_PLACED whatever its status. "
        "For orders purchased on or before now, canceled and unavailable use the final status "
        "(Olist has no cancellation timestamp).\n\n"
        + md_table(["stage", "orders", "share"], rows)
        + "\n"
    )


def _carrier_before_purchase_section(con) -> str:
    """Who is lost at checkpoint B because the carrier time is earlier than the purchase."""
    base = (
        "FROM feature_exclusions e JOIN silver.orders o ON o.order_id = e.order_id "
        "JOIN silver.order_label l ON l.order_id = e.order_id "
        "WHERE e.checkpoint = 'B' AND e.reason_code = 'CARRIER_BEFORE_PURCHASE'"
    )
    total = _one(con, f"SELECT COUNT(*) {base}")
    by_month = con.execute(
        "SELECT strftime(date_trunc('month', o.order_purchase_timestamp), '%Y-%m'), COUNT(*) "
        f"{base} GROUP BY 1 ORDER BY 1"
    ).fetchall()
    by_label = con.execute(
        "SELECT CASE WHEN l.label_status = 'LABELED' THEN 'LABELED' ELSE l.exclusion_reason END, "
        f"COUNT(*) {base} GROUP BY 1 ORDER BY 2 DESC, 1"
    ).fetchall()
    by_split = {
        split: (n, late)
        for split, n, late in con.execute(
            "SELECT a.split, COUNT(*), COUNT(*) FILTER (WHERE a.is_late) "
            "FROM frame_A a JOIN feature_exclusions e ON e.order_id = a.order_id "
            "AND e.checkpoint = 'B' AND e.reason_code = 'CARRIER_BEFORE_PURCHASE' GROUP BY 1"
        ).fetchall()
    }
    labeled_n = sum(n for n, _ in by_split.values())
    labeled_late = sum(late for _, late in by_split.values())
    test_n, test_late = con.execute(
        "SELECT COUNT(*), COUNT(*) FILTER (WHERE is_late) FROM frame_A WHERE split = 'TEST'"
    ).fetchone()
    excluded_test_n, excluded_test_late = by_split.get("TEST", (0, 0))
    split_rows = [
        [s, by_split.get(s, (0, 0))[0], pct(by_split.get(s, (0, 0))[1], by_split.get(s, (0, 0))[0])]
        for s in frames.SPLITS
    ]
    rate_rows = [
        ["excluded orders, all labeled", labeled_n, labeled_late, pct(labeled_late, labeled_n)],
        ["excluded orders, labeled and in frame_A TEST", excluded_test_n, excluded_test_late,
         pct(excluded_test_late, excluded_test_n)],
        ["ALL rows of frame_A TEST", test_n, test_late, pct(test_late, test_n)],
    ]  # fmt: skip
    parts = [
        "## 9. Checkpoint B exclusions, CARRIER_BEFORE_PURCHASE",
        (
            "Orders excluded from features_B because the carrier time is earlier than the "
            f"purchase: {total:,}."
        ),
        (
            "Why it matters: these orders are missing from the checkpoint B comparison, so if "
            "they are not typical (for example if they are late more often) B is scored on a "
            "slightly different set of orders than A."
        ),
        "### By purchase month",
        md_table(["month", "orders"], by_month),
        "### By label status",
        md_table(["label status", "orders"], by_label),
        "### Labeled ones: frame_A split",
        md_table(["split", "orders", "late rate"], split_rows),
        "### Late rate versus frame_A TEST",
        md_table(["group", "orders", "late", "late rate"], rate_rows),
    ]
    return "\n\n".join(parts) + "\n"


def build_feature_summary(con, candidates_path=None) -> str:
    """The whole feature summary report as text."""
    candidates_path = candidates_path or config.REPORTS_DIR / "olist_split_candidates.md"
    parts = [
        "# Olist feature summary\n\nGenerated by code. Every number is computed from the data.\n",
        _identity_section(con),
        _null_section(con),
        _numeric_section(con),
        _facts_section(con),
        _centroid_section(con),
        _frame_section(con, candidates_path),
        _history_share_section(con),
        _stage_section(con),
        _carrier_before_purchase_section(con),
    ]
    return "\n".join(parts)
