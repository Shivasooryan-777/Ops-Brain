"""Score the cleaning pipeline against the hidden answer key.

This is the ONLY code (with scripts/score_legacy.py) that reads the answer key.
It reads the finished silver database read-only and joins to it by (source, source_row_number).
All numbers in the report are computed here from the data.
"""

import itertools
from pathlib import Path

import pandas as pd

from opsbrain import config
from opsbrain.clean.sellers import normalize_name
from opsbrain.store.db import get_connection

# Which key fault codes the cleaner must quarantine, and the reason it must give.
EXPECTED_REASON = {
    "DATE_FORMAT": "DATE_FORMAT_MISMATCH",
    "DATE_IMPOSSIBLE": "DATE_IMPOSSIBLE",
    "ORDER_REF_BLANK": "ORDER_REF_BLANK",
    "STATUS_JUNK": "STATUS_UNMAPPED",
    "AMOUNT_JUNK": "AMOUNT_UNPARSEABLE",
    "SEQUENCE_IMPOSSIBLE": "DELIVERED_BEFORE_HANDOVER",
}
FAULTS_A = ["DATE_FORMAT", "DATE_IMPOSSIBLE", "ORDER_REF_BLANK", "STATUS_JUNK", "AMOUNT_JUNK"]
FAULTS_B = ["DATE_FORMAT", "DATE_IMPOSSIBLE", "SEQUENCE_IMPOSSIBLE", "ORDER_REF_BLANK"]
TRAP_SCENARIOS = ["trap_different_area", "trap_same_pincode"]

# Silver column (as text) vs the key column it must equal.
COMPARE_A = [
    ("order_date", "strftime(s.order_date, '%Y-%m-%d %H:%M')", "true_order_date"),
    ("status", "s.status", "true_status"),
    ("payment_mode", "s.payment_mode", "true_payment_mode"),
    ("unit_price_inr", "CAST(s.unit_price_inr AS VARCHAR)", "true_unit_price_inr"),
    ("freight_inr", "CAST(s.freight_inr AS VARCHAR)", "true_freight_inr"),
]
COMPARE_B = [
    ("handover_date", "CAST(s.handover_date AS VARCHAR)", "true_handover_date"),
    ("promised_date", "CAST(s.promised_date AS VARCHAR)", "true_promised_date"),
    ("delivered_date", "CAST(s.delivered_date AS VARCHAR)", "true_delivered_date"),
    ("courier_status", "s.courier_status", "true_courier_status"),
]


def _read_key(answer_key_dir: Path, name: str) -> pd.DataFrame:
    """Read one key file as text (blank stays an empty string)."""
    return pd.read_csv(Path(answer_key_dir) / name, dtype=str, keep_default_na=False)


# ------------------------------------------------------------------ sources A and B


def _locations(con, silver, quarantine, dropped) -> pd.DataFrame:
    """For every source row: is it in silver, in quarantine (with reason) or dropped (kind)?"""
    return con.execute(
        f"""
        SELECT k.source_row_number, k.record_uid, k.fault_code, k.duplicate_kind,
               k.version_rank, k.anomaly,
               s.source_row_number IS NOT NULL AS in_silver,
               q.reason AS q_reason, d.kind AS d_kind
        FROM key_table k
        LEFT JOIN {silver} s ON s.source_row_number = k.source_row_number
        LEFT JOIN {quarantine} q ON q.source_row_number = k.source_row_number
        LEFT JOIN {dropped} d ON d.source_row_number = k.source_row_number
        """
    ).df()


def _score_quarantine(loc: pd.DataFrame, faults: list) -> dict:
    """Parts A and B: detection of faults, and false quarantines."""
    per_fault = []
    for fault in faults:
        rows = loc[loc["fault_code"] == fault]
        quarantined = rows["q_reason"].notna()
        correct = quarantined & (rows["q_reason"] == EXPECTED_REASON[fault])
        per_fault.append(
            {
                "fault": fault,
                "rows": len(rows),
                "detected": int(quarantined.sum()),
                "correct_reason": int(correct.sum()),
                "wrong_reason": int((quarantined & ~correct).sum()),
                "missed": int((~quarantined).sum()),
            }
        )
    # Real-data anomalies (see _mark_anomalies) are scored separately, not as false quarantines.
    clean = loc[(loc["fault_code"] == "") & ~loc["anomaly"]]
    false_q = clean[clean["q_reason"].notna()]
    anomalies = loc[loc["anomaly"]]
    return {
        "per_fault": per_fault,
        "anomalies": len(anomalies),
        "anomalies_correct": int((anomalies["q_reason"] == "DELIVERED_BEFORE_HANDOVER").sum()),
        "false_quarantines": len(false_q),
        "false_by_reason": false_q["q_reason"].value_counts().sort_index().to_dict(),
    }


def _score_duplicates(loc: pd.DataFrame) -> dict:
    """Part D: one silver row per fault-free record, and it is the latest version."""
    clean = loc[(loc["fault_code"] == "") & ~loc["anomaly"]]
    silver_per_record = clean.groupby("record_uid")["in_silver"].sum()
    silver_rows = clean[clean["in_silver"]]
    key_kinds = loc["duplicate_kind"].value_counts().to_dict()
    dropped_kinds = loc["d_kind"].dropna().value_counts().to_dict()
    return {
        "records": len(silver_per_record),
        "missing": int((silver_per_record == 0).sum()),
        "several_silver_rows": int((silver_per_record > 1).sum()),
        "stale_survivors": int((silver_rows["version_rank"] != "0").sum()),
        "dropped_exact": int(dropped_kinds.get("EXACT_DUPLICATE", 0)),
        "dropped_superseded": int(dropped_kinds.get("SUPERSEDED_BY_LATER_UPDATE", 0)),
        "key_exact": int(key_kinds.get("exact", 0)),
        "key_stale": int(key_kinds.get("stale", 0)),
    }


def _score_values(con, silver: str, columns: list) -> dict:
    """Part E: count silver values that differ from the key, column by column."""
    result = {}
    for name, silver_sql, key_column in columns:
        count = con.execute(
            f"""SELECT count(*) FROM {silver} s JOIN key_table k
                ON k.source_row_number = s.source_row_number
                WHERE ({silver_sql}) IS DISTINCT FROM NULLIF(k.{key_column}, '')"""
        ).fetchall()[0][0]
        result[name] = int(count)
    return result


def _score_accounting(loc: pd.DataFrame) -> dict:
    """Part G: read = silver + quarantine + dropped, and each row is in exactly one place."""
    places = loc["in_silver"].astype(int) + loc["q_reason"].notna() + loc["d_kind"].notna()
    return {
        "read": len(loc),
        "silver": int(loc["in_silver"].sum()),
        "quarantine": int(loc["q_reason"].notna().sum()),
        "dropped": int(loc["d_kind"].notna().sum()),
        "rows_not_in_exactly_one_place": int((places != 1).sum()),
    }


def _mark_anomalies(key: pd.DataFrame, source: str) -> pd.DataFrame:
    """Add a boolean `anomaly` column and make source_row_number a number.

    Real-data anomaly (Source B only), computed from the key's true values: no injected fault,
    and a true delivered date that is earlier than the true hand-over date. These come from the
    underlying Olist data, not from our fault injection. (ISO dates compare correctly as text.)
    """
    key = key.assign(source_row_number=key["source_row_number"].astype(int))
    if source == "B":
        delivered = key["true_delivered_date"]
        anomaly = (
            (key["fault_code"] == "") & (delivered != "") & (delivered < key["true_handover_date"])
        )
    else:
        anomaly = pd.Series(False, index=key.index)
    return key.assign(anomaly=anomaly)


def _score_source_a(con, key: pd.DataFrame) -> dict:
    con.register("key_table", _mark_anomalies(key, "A"))
    loc = _locations(
        con, "silver_order_lines", "quarantine_order_lines", "dropped_duplicates_order_lines"
    )
    loc["version_rank"] = loc["version_rank"].astype(str)
    result = _score_quarantine(loc, FAULTS_A)
    result["duplicates"] = _score_duplicates(loc)
    result["values"] = _score_values(con, "silver_order_lines", COMPARE_A)
    result["accounting"] = _score_accounting(loc)
    result["pincode"] = _score_pincode(con)
    return result


def _score_source_b(con, key: pd.DataFrame) -> dict:
    con.register("key_table", _mark_anomalies(key, "B"))
    loc = _locations(con, "silver_dispatch", "quarantine_dispatch", "dropped_duplicates_dispatch")
    loc["version_rank"] = loc["version_rank"].astype(str)
    result = _score_quarantine(loc, FAULTS_B)
    result["duplicates"] = _score_duplicates(loc)
    result["values"] = _score_values(con, "silver_dispatch", COMPARE_B)
    result["accounting"] = _score_accounting(loc)
    return result


def _score_pincode(con) -> dict:
    """Part C: bad pincodes must be NULL and invalid; every other silver pincode must be exact."""
    rows = con.execute(
        """SELECT k.fault_code = 'PINCODE_BAD' AS bad_row, s.customer_pincode,
                  s.pincode_valid, k.true_customer_pincode
           FROM silver_order_lines s JOIN key_table k ON k.source_row_number = s.source_row_number"""
    ).df()
    bad = rows[rows["bad_row"]]
    good = rows[~rows["bad_row"]]
    bad_ok = bad["customer_pincode"].isna() & (~bad["pincode_valid"])
    good_ok = (good["customer_pincode"] == good["true_customer_pincode"]) & good["pincode_valid"]
    return {
        "bad_rows": len(bad),
        "bad_correct": int(bad_ok.sum()),
        "bad_wrong": int((~bad_ok).sum()),
        "other_rows": len(good),
        "other_correct": int(good_ok.sum()),
        "other_wrong": int((~good_ok).sum()),
    }


# ------------------------------------------------------------------------- sellers


def _pair(a: str, b: str) -> tuple:
    return (a, b) if a < b else (b, a)


def _score_sellers(con, key_sellers: pd.DataFrame, key_a: pd.DataFrame, legacy_dir) -> dict:
    """Part F: seller resolution against the true seller ids."""
    code_map = con.execute("SELECT seller_code, entity_id FROM seller_code_map").df()
    review = con.execute("SELECT code_a, code_b, reason FROM seller_review_list").df()
    names = pd.read_csv(Path(legacy_dir) / "erp_sellers.csv", dtype=str, keep_default_na=False)
    normalized = {r.seller_code: normalize_name(r.seller_name) for r in names.itertuples()}

    entity_of = dict(zip(code_map["seller_code"], code_map["entity_id"], strict=True))
    true_of = dict(zip(key_sellers["seller_code"], key_sellers["true_seller_id"], strict=True))
    true_city = dict(zip(key_sellers["seller_code"], key_sellers["true_city"], strict=True))
    true_pin = dict(zip(key_sellers["seller_code"], key_sellers["true_pincode"], strict=True))
    review_pairs = {_pair(a, b) for a, b in zip(review["code_a"], review["code_b"], strict=True)}

    # Codes grouped by true seller and by entity.
    by_true, by_entity = {}, {}
    for code, true_id in true_of.items():
        by_true.setdefault(true_id, []).append(code)
        by_entity.setdefault(entity_of[code], []).append(code)

    same_pairs = [_pair(a, b) for g in by_true.values() for a, b in itertools.combinations(g, 2)]
    merged = [p for p in same_pairs if entity_of[p[0]] == entity_of[p[1]]]
    listed = [p for p in same_pairs if p not in set(merged) and p in review_pairs]

    wrong = [
        _pair(a, b)
        for g in by_entity.values()
        for a, b in itertools.combinations(g, 2)
        if true_of[a] != true_of[b]
    ]
    unavoidable = [
        p
        for p in wrong
        if normalized[p[0]] == normalized[p[1]]
        and true_city[p[0]] == true_city[p[1]]
        and true_pin[p[0]] == true_pin[p[1]]
    ]

    traps = {}
    for scenario in TRAP_SCENARIOS:
        rows = key_sellers[key_sellers["scenario"] == scenario]
        pairs = {_pair(r.seller_code, r.partner_code) for r in rows.itertuples() if r.partner_code}
        merged_n = sum(1 for a, b in pairs if entity_of[a] == entity_of[b])
        listed_n = sum(1 for p in pairs if entity_of[p[0]] != entity_of[p[1]] and p in review_pairs)
        traps[scenario] = {
            "pairs": len(pairs),
            "wrongly_merged": merged_n,
            "in_review_list": listed_n,
            "separated": len(pairs) - merged_n - listed_n,
        }

    same_in_review = sum(1 for p in review_pairs if true_of[p[0]] == true_of[p[1]])
    mixed_entities = [e for e, g in by_entity.items() if len({true_of[c] for c in g}) > 1]
    mixed_set = set(mixed_entities)
    lines = con.execute("SELECT s.seller_entity_id FROM silver_order_lines s").df()[
        "seller_entity_id"
    ]
    return {
        "same_pairs": len(same_pairs),
        "same_merged": len(merged),
        "same_in_review": len(listed),
        "same_missed": len(same_pairs) - len(merged) - len(listed),
        "wrong_merges": len(wrong),
        "wrong_unavoidable": len(unavoidable),
        "wrong_avoidable": len(wrong) - len(unavoidable),
        "traps": traps,
        "review_pairs": len(review_pairs),
        "review_same": same_in_review,
        "review_different": len(review_pairs) - same_in_review,
        "mixed_entities": len(mixed_entities),
        "lines_affected": int(lines.isin(mixed_set).sum()),
        "lines_total": len(lines),
    }


# ------------------------------------------------------------------ the main entry


def _quality_bar(a: dict, b: dict, sellers: dict) -> list:
    """List of (check, passed, evidence)."""

    def detection(result):
        return sum(f["missed"] + f["wrong_reason"] for f in result["per_fault"])

    def value_errors(result):
        return sum(result["values"].values())

    def dup_errors(result):
        d = result["duplicates"]
        return d["stale_survivors"] + d["missing"] + d["several_silver_rows"]

    pin = a["pincode"]
    det = detection(a) + detection(b)
    false_q = a["false_quarantines"] + b["false_quarantines"]
    dups = dup_errors(a) + dup_errors(b)
    values = value_errors(a) + value_errors(b)
    accounting = (
        a["accounting"]["rows_not_in_exactly_one_place"]
        + b["accounting"]["rows_not_in_exactly_one_place"]
    )
    balanced = all(
        r["accounting"]["read"]
        == r["accounting"]["silver"] + r["accounting"]["quarantine"] + r["accounting"]["dropped"]
        for r in (a, b)
    )
    found, correct = b["anomalies"], b["anomalies_correct"]
    return [
        ("A. Every fault quarantined with the correct reason", det == 0, f"{det} missed or wrong"),
        (
            "A2. Real-data anomalies: every one is quarantined with reason DELIVERED_BEFORE_HANDOVER",
            found == correct,
            f"{found} found, {correct} correctly quarantined",
        ),
        (
            "B. Zero false quarantines (real-data anomalies excluded)",
            false_q == 0,
            f"{false_q} false quarantines",
        ),
        (
            "C. Zero wrong pincodes",
            pin["bad_wrong"] + pin["other_wrong"] == 0,
            f"{pin['bad_wrong'] + pin['other_wrong']} wrong",
        ),
        (
            "D. Zero stale survivors and zero missing records (real-data anomalies excluded)",
            dups == 0,
            f"{dups} problems",
        ),
        ("E. Zero silent wrong values", values == 0, f"{values} mismatches"),
        (
            "F. Zero AVOIDABLE wrong seller merges",
            sellers["wrong_avoidable"] == 0,
            f"{sellers['wrong_avoidable']} avoidable",
        ),
        (
            "G. Row accounting holds for both sources",
            balanced and accounting == 0,
            f"{accounting} rows not in exactly one place",
        ),
    ]


def score_legacy(silver_db_path, answer_key_dir, legacy_dir=None) -> dict:
    """Score the silver database against the answer key. Returns all numbers and the quality bar."""
    legacy_dir = config.LEGACY_DIR if legacy_dir is None else legacy_dir
    key_a = _read_key(answer_key_dir, "key_order_lines.csv")
    key_b = _read_key(answer_key_dir, "key_dispatch.csv")
    key_s = _read_key(answer_key_dir, "key_sellers.csv")
    con = get_connection(silver_db_path, read_only=True)
    try:
        a = _score_source_a(con, key_a)
        b = _score_source_b(con, key_b)
        con.register("key_table", _mark_anomalies(key_a, "A"))
        sellers = _score_sellers(con, key_s, key_a, legacy_dir)
    finally:
        con.close()
    return {"a": a, "b": b, "sellers": sellers, "quality_bar": _quality_bar(a, b, sellers)}


# ------------------------------------------------------------------------- report


def _table(headers: list, rows: list) -> list:
    lines = ["| " + " | ".join(headers) + " |", "|" + "---|" * len(headers)]
    lines += ["| " + " | ".join(str(cell) for cell in row) + " |" for row in rows]
    return lines + [""]


def _quarantine_section(label: str, result: dict) -> list:
    lines = [f"### {label}: faults that must be quarantined", ""]
    rows = [
        [f["fault"], f["rows"], f["detected"], f["correct_reason"], f["wrong_reason"], f["missed"]]
        for f in result["per_fault"]
    ]
    lines += _table(
        ["fault code", "key rows", "detected", "correct reason", "wrong reason", "missed"], rows
    )
    lines += [
        f"False quarantines (rows with no fault that were quarantined): {result['false_quarantines']}",
        "",
    ]
    if result["anomalies"]:
        lines += [
            (
                f"Real-data anomalies excluded from checks B and D: {result['anomalies']} "
                f"({result['anomalies_correct']} correctly quarantined as DELIVERED_BEFORE_HANDOVER)."
            ),
            "",
        ]
    if result["false_by_reason"]:
        lines += _table(
            ["reason of the false quarantine", "rows"], list(result["false_by_reason"].items())
        )
    return lines


def _source_details(label: str, result: dict) -> list:
    d, acc = result["duplicates"], result["accounting"]
    lines = [f"### {label}: duplicates", ""]
    lines += _table(
        ["measure", "value"],
        [
            ["fault-free records", d["records"]],
            ["records missing from silver", d["missing"]],
            ["records with more than one silver row", d["several_silver_rows"]],
            ["stale survivors (silver row is not the latest version)", d["stale_survivors"]],
            ["dropped EXACT_DUPLICATE vs key 'exact'", f"{d['dropped_exact']} vs {d['key_exact']}"],
            [
                "dropped SUPERSEDED_BY_LATER_UPDATE vs key 'stale'",
                f"{d['dropped_superseded']} vs {d['key_stale']}",
            ],
        ],
    )
    lines += [f"### {label}: silent wrong values (mismatches against the key)", ""]
    lines += _table(["column", "mismatches"], list(result["values"].items()))
    lines += [f"### {label}: row accounting", ""]
    lines += _table(
        ["rows read", "silver", "quarantine", "dropped", "sum", "rows not in exactly one place"],
        [
            [
                acc["read"],
                acc["silver"],
                acc["quarantine"],
                acc["dropped"],
                acc["silver"] + acc["quarantine"] + acc["dropped"],
                acc["rows_not_in_exactly_one_place"],
            ]
        ],
    )
    return lines


def render_report(result: dict) -> str:
    """Turn the score numbers into the markdown report (computed numbers only)."""
    a, b, s = result["a"], result["b"], result["sellers"]
    lines = ["# LEGACY CLEANING SCORE (all values computed)", ""]
    lines += ["## Quality bar", ""]
    lines += _table(
        ["check", "result", "evidence"],
        [
            [name, "PASS" if ok else "FAIL", evidence]
            for name, ok, evidence in result["quality_bar"]
        ],
    )
    lines += ["## A and B. Quarantine detection and false quarantines", ""]
    lines += _quarantine_section("Source A (order lines)", a)
    lines += _quarantine_section("Source B (dispatch)", b)
    lines += ["## C. Pincodes (Source A)", ""]
    p = a["pincode"]
    lines += _table(
        ["group", "silver rows", "correct", "wrong"],
        [
            [
                "PINCODE_BAD rows (must be NULL and not valid)",
                p["bad_rows"],
                p["bad_correct"],
                p["bad_wrong"],
            ],
            [
                "all other rows (must equal the true pincode)",
                p["other_rows"],
                p["other_correct"],
                p["other_wrong"],
            ],
        ],
    )
    lines += ["## D, E and G. Duplicates, silent wrong values, row accounting", ""]
    lines += _source_details("Source A", a)
    lines += _source_details("Source B", b)
    lines += ["## F. Seller resolution", ""]
    lines += _table(
        ["measure", "value"],
        [
            ["true-same code pairs (total)", s["same_pairs"]],
            ["... auto-merged", s["same_merged"]],
            ["... in the review list", s["same_in_review"]],
            ["... missed (neither)", s["same_missed"]],
            ["wrong merges (same entity, different true seller)", s["wrong_merges"]],
            ["... AVOIDABLE", s["wrong_avoidable"]],
            [
                "... UNAVOIDABLE (identical normalized names, same true city and pincode)",
                s["wrong_unavoidable"],
            ],
            ["review-list pairs (total)", s["review_pairs"]],
            ["... truly the same seller", s["review_same"]],
            ["... different sellers", s["review_different"]],
            ["entities containing more than one true seller", s["mixed_entities"]],
            [
                "silver order lines whose entity has more than one true seller",
                f"{s['lines_affected']} of {s['lines_total']}",
            ],
        ],
    )
    lines += ["Designed trap pairs:", ""]
    lines += _table(
        ["scenario", "pairs", "separated", "in review list", "wrongly merged"],
        [
            [name, t["pairs"], t["separated"], t["in_review_list"], t["wrongly_merged"]]
            for name, t in s["traps"].items()
        ],
    )
    lines += [
        "## Limits",
        "",
        "- The answer key was generated by us, so this score describes our own synthetic mess only.",
        "- Day/month swaps that still fit the declared date format are not simulated and could not be detected.",
        (
            "- The answer key marks the real-data anomalies as having no injected fault, but they "
            "violate rule R-ROW-B because they come from the underlying Olist data."
        ),
        "- Seller names, cities and pincodes are invented.",
        "- Results describe this synthetic mess only; they do not predict performance on real data.",
        "",
    ]
    return "\n".join(lines)
