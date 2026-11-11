"""Generate the messy legacy exports and the hidden answer key (deterministic)."""

import csv
import json
import statistics
from pathlib import Path

from opsbrain import config
from opsbrain.legacy import dispatch, order_lines, sellers, settings
from opsbrain.store.db import get_connection

SELLER_COLUMNS = ["seller_code", "seller_name", "city", "pincode", "seller_notes"]
KEY_SELLER_COLUMNS = [
    "seller_code", "true_seller_id", "scenario", "is_primary_row", "partner_code",
    "name_similarity", "true_city", "true_pincode",
]  # fmt: skip
KEY_A_COLUMNS = [
    "source_row_number", "record_uid", "true_order_id", "true_line_no", "true_seller_id",
    "true_seller_code", "true_order_date", "true_status", "true_payment_mode",
    "true_customer_pincode", "true_unit_price_inr", "true_freight_inr", "version_rank",
    "duplicate_kind", "fault_code",
]  # fmt: skip
KEY_B_COLUMNS = [
    "source_row_number", "record_uid", "true_order_id", "true_handover_date",
    "true_promised_date", "true_delivered_date", "true_courier_status", "version_rank",
    "duplicate_kind", "fault_code",
]  # fmt: skip


def open_bronze():
    """Open bronze.duckdb READ-ONLY (through the one allowed connection function)."""
    return get_connection(config.BRONZE_DB, read_only=True)


def _inside(path: Path, folder: Path) -> bool:
    return path == folder or folder in path.parents


def _check_dirs(legacy_dir, answer_key_dir):
    """Refuse unsafe output folders BEFORE anything is written."""
    legacy, key = Path(legacy_dir).resolve(), Path(answer_key_dir).resolve()
    for d in (legacy, key):
        if not _inside(d, config.PROJECT_ROOT):
            raise ValueError(f"Refusing {d}: outside the project folder.")
        if _inside(d, config.RAW_DIR.resolve()):
            raise ValueError(f"Refusing {d}: inside data/raw.")
    if legacy == key:
        raise ValueError("Refusing: the legacy folder and the answer-key folder are the same.")
    return legacy, key


def _write_csv(path: Path, columns, rows):
    """Write rows as UTF-8 text with \\n line endings."""
    with open(path, "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=columns, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def _manifest() -> dict:
    """What a customer would hand over. No seed, no fault rates, nothing from the answer key."""

    def entry(date_format=None, date_columns=None):
        e = {"delimiter": ",", "encoding": "utf-8"}
        if date_format:
            e["date_format"] = date_format
            e["date_columns"] = date_columns
        return e

    return {
        "files": {
            "erp_sellers.csv": entry(),
            "erp_order_lines.csv": entry(
                settings.SOURCE_A_DATE_FORMAT, ["order_date", "last_updated"]
            ),
            "warehouse_dispatch.csv": entry(
                settings.SOURCE_B_DATE_FORMAT,
                ["handover_date", "promised_date", "delivered_date", "last_updated"],
            ),
        },
        "fx_rate_brl_to_inr": str(settings.BRL_TO_INR),
        "fx_rate_note": "approximate, display only",
    }


def _count_by(key_rows, field, values):
    return {v: sum(1 for k in key_rows if k[field] == v) for v in values}


def _source_counts(key_rows, base_rows, fault_codes):
    return {
        "total_rows": len(key_rows),
        "base_rows": base_rows,
        "extra_rows": len(key_rows) - base_rows,
        "faults": _count_by(key_rows, "fault_code", fault_codes),
        "duplicates": _count_by(key_rows, "duplicate_kind", settings.DUPLICATE_KINDS),
    }


def _seller_counts(key_rows, info, codes, a_rows):
    scen = info["scenario"]
    entities = {s: sum(1 for v in scen.values() if v == s) for s in settings.SELLER_SCENARIOS}
    sims = {}
    for k in key_rows:
        if k["name_similarity"] == "":
            continue
        # A trap pair shares one value, so count it once (from the lower code).
        if k["partner_code"] and k["seller_code"] > k["partner_code"]:
            continue
        sims.setdefault(k["scenario"], []).append(k["name_similarity"])
    spread = {s: (min(v), statistics.median(v), max(v)) for s, v in sims.items()}
    used = {r["seller_code"] for r in a_rows}
    all_codes = [c for cs in codes.values() for c in cs]
    return {
        "sellers": len(codes),
        "rows": len(key_rows),
        "extra_rows": len(key_rows) - len(codes),
        "entities_by_scenario": entities,
        "variant_entities_with_two_rows": info["n_two_rows"],
        "codes_never_used": sum(1 for c in all_codes if c not in used),
        "similarity": spread,
    }


def generate_all(legacy_dir, answer_key_dir, seed: int = settings.SEED) -> dict:
    """Build every export and key file. Returns computed counts for the summary."""
    legacy, key_dir = _check_dirs(legacy_dir, answer_key_dir)

    con = open_bronze()
    try:
        seller_ids = [
            r[0] for r in con.execute(f"SELECT seller_id FROM {settings.SELLERS_TABLE}").fetchall()
        ]
        a_base = order_lines.load_base_rows(con)
        b_base = dispatch.load_base_rows(con)
    finally:
        con.close()

    s_rows, s_key, codes, s_info = sellers.build_sellers(seller_ids, seed)
    a_rows, a_key, a_info = order_lines.build_order_lines(a_base, codes, seed)
    b_rows, b_key, b_info = dispatch.build_dispatch(b_base, seed)

    legacy.mkdir(parents=True, exist_ok=True)
    key_dir.mkdir(parents=True, exist_ok=True)
    _write_csv(legacy / "erp_sellers.csv", SELLER_COLUMNS, s_rows)
    _write_csv(legacy / "erp_order_lines.csv", order_lines.SOURCE_A_COLUMNS, a_rows)
    _write_csv(legacy / "warehouse_dispatch.csv", dispatch.SOURCE_B_COLUMNS, b_rows)
    with open(legacy / "source_manifest.json", "w", encoding="utf-8", newline="") as f:
        json.dump(_manifest(), f, indent=2)
        f.write("\n")
    _write_csv(key_dir / "key_sellers.csv", KEY_SELLER_COLUMNS, s_key)
    _write_csv(key_dir / "key_order_lines.csv", KEY_A_COLUMNS, a_key)
    _write_csv(key_dir / "key_dispatch.csv", KEY_B_COLUMNS, b_key)

    a_faults = list(settings.FAULT_RATES_A)
    b_faults = list(settings.FAULT_RATES_B)
    return {
        "seed": seed,
        "fx_rate": str(settings.BRL_TO_INR),
        "date_format_a": settings.SOURCE_A_DATE_FORMAT,
        "date_format_b": settings.SOURCE_B_DATE_FORMAT,
        "rows_per_file": {
            "erp_sellers.csv": len(s_rows),
            "erp_order_lines.csv": len(a_rows),
            "warehouse_dispatch.csv": len(b_rows),
        },
        "source_a": _source_counts(a_key, a_info["base_rows"], a_faults),
        "source_b": _source_counts(b_key, b_info["base_rows"], b_faults),
        "sellers": _seller_counts(s_key, s_info, codes, a_rows),
    }
