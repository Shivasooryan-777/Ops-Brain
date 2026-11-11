"""Checks on the generated legacy exports and answer key (real bronze data required)."""

import csv
import hashlib
import json
import re
from datetime import datetime

import pytest

from opsbrain.legacy import settings
from opsbrain.legacy.generate import generate_all, open_bronze

LEGACY_FILES = [
    "erp_sellers.csv",
    "erp_order_lines.csv",
    "warehouse_dispatch.csv",
    "source_manifest.json",
]
KEY_FILES = ["key_sellers.csv", "key_order_lines.csv", "key_dispatch.csv"]
FORBIDDEN_HEADERS = {
    "record_uid",
    "version_rank",
    "duplicate_kind",
    "fault_code",
    "scenario",
    "is_primary_row",
    "partner_code",
    "name_similarity",
}
CELLS_B = ["handover_date", "promised_date", "delivered_date"]


def read_csv(path):
    with open(path, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def parses(text, fmt):
    try:
        datetime.strptime(text, fmt)
        return True
    except ValueError:
        return False


@pytest.fixture(scope="module")
def dirs(tmp_path_factory):
    """Two runs with the same seed and one with a different seed."""
    base = tmp_path_factory.mktemp("legacy_gen")
    result = {n: (base / n / "legacy", base / n / "key") for n in ("one", "two", "other")}
    generate_all(*result["one"])
    generate_all(*result["two"])
    generate_all(*result["other"], seed=settings.SEED + 1)
    return result


@pytest.fixture(scope="module")
def sql_counts():
    """N_A and N_B computed independently with SQL."""
    con = open_bronze()
    try:
        n_a = con.execute(
            f"SELECT COUNT(*) FROM {settings.ITEMS_TABLE} i "
            f"JOIN {settings.ORDERS_TABLE} o ON i.order_id = o.order_id"
        ).fetchone()[0]
        n_b = con.execute(
            f"SELECT COUNT(*) FROM {settings.ORDERS_TABLE} "
            "WHERE order_delivered_carrier_date IS NOT NULL AND order_delivered_carrier_date <> ''"
        ).fetchone()[0]
    finally:
        con.close()
    return n_a, n_b


def test_row_counts(dirs, sql_counts):
    legacy, _ = dirs["one"]
    n_a, n_b = sql_counts
    extra_a = round(settings.DUP_RATES_A["exact"] * n_a) + round(
        settings.DUP_RATES_A["stale"] * n_a
    )
    extra_b = round(settings.DUP_RATES_B["exact"] * n_b) + round(
        settings.DUP_RATES_B["stale"] * n_b
    )
    assert len(read_csv(legacy / "erp_order_lines.csv")) == n_a + extra_a
    assert len(read_csv(legacy / "warehouse_dispatch.csv")) == n_b + extra_b


def test_fault_and_duplicate_counts_match_rates(dirs, sql_counts):
    _, key = dirs["one"]
    n_a, n_b = sql_counts
    cases = [
        ("key_order_lines.csv", n_a, settings.FAULT_RATES_A, settings.DUP_RATES_A),
        ("key_dispatch.csv", n_b, settings.FAULT_RATES_B, settings.DUP_RATES_B),
    ]
    for file, n, fault_rates, dup_rates in cases:
        rows = read_csv(key / file)
        for code, rate in fault_rates.items():
            assert sum(r["fault_code"] == code for r in rows) == round(rate * n), (file, code)
        for kind, rate in dup_rates.items():
            assert sum(r["duplicate_kind"] == kind for r in rows) == round(rate * n), (file, kind)


def test_determinism(dirs):
    for name in LEGACY_FILES:
        assert sha(dirs["one"][0] / name) == sha(dirs["two"][0] / name), name
    for name in KEY_FILES:
        assert sha(dirs["one"][1] / name) == sha(dirs["two"][1] / name), name
    other = sha(dirs["other"][0] / "erp_order_lines.csv")
    assert sha(dirs["one"][0] / "erp_order_lines.csv") != other


def test_key_coverage(dirs):
    legacy, key = dirs["one"]
    pairs = [
        ("erp_order_lines.csv", "key_order_lines.csv"),
        ("warehouse_dispatch.csv", "key_dispatch.csv"),
    ]
    for export, keyfile in pairs:
        n = len(read_csv(legacy / export))
        numbers = [int(r["source_row_number"]) for r in read_csv(key / keyfile)]
        assert numbers == list(range(1, n + 1))
    sellers = read_csv(legacy / "erp_sellers.csv")
    key_sellers = read_csv(key / "key_sellers.csv")
    assert [r["seller_code"] for r in sellers] == [r["seller_code"] for r in key_sellers]
    assert len({r["seller_code"] for r in sellers}) == len(sellers)


def test_no_key_leakage(dirs):
    legacy, _ = dirs["one"]
    for name in LEGACY_FILES[:3]:
        with open(legacy / name, encoding="utf-8") as f:
            header = f.readline().strip().split(",")
        for h in header:
            assert not h.startswith("true_") and h not in FORBIDDEN_HEADERS, (name, h)
    text = (legacy / "source_manifest.json").read_text(encoding="utf-8")
    assert str(settings.SEED) not in text
    assert "fault" not in text.lower() and "DUP_" not in text
    assert json.loads(text)["fx_rate_brl_to_inr"] == str(settings.BRL_TO_INR)


def test_dates_match_declared_formats_source_a(dirs):
    legacy, key = dirs["one"]
    fa = settings.SOURCE_A_DATE_FORMAT
    rows = read_csv(legacy / "erp_order_lines.csv")
    keys = read_csv(key / "key_order_lines.csv")
    for row, k in zip(rows, keys):
        assert parses(row["last_updated"], fa)
        if k["fault_code"] in ("DATE_FORMAT", "DATE_IMPOSSIBLE"):
            assert not parses(row["order_date"], fa)
        else:
            assert parses(row["order_date"], fa)
            parsed = datetime.strptime(row["order_date"], fa)
            assert parsed.strftime("%Y-%m-%d %H:%M") == k["true_order_date"]


def test_dates_match_declared_formats_source_b(dirs):
    legacy, key = dirs["one"]
    fb = settings.SOURCE_B_DATE_FORMAT
    rows = read_csv(legacy / "warehouse_dispatch.csv")
    keys = read_csv(key / "key_dispatch.csv")
    for row, k in zip(rows, keys):
        assert parses(row["last_updated"], fb)
        if k["fault_code"] in ("DATE_FORMAT", "DATE_IMPOSSIBLE"):
            assert any(row[c] and not parses(row[c], fb) for c in CELLS_B)
            continue
        for c in CELLS_B:
            true = k["true_" + c]
            if row[c] == "":
                assert true == "" or k["duplicate_kind"] == "stale"
                continue
            assert parses(row[c], fb)
            if not (c == "delivered_date" and k["fault_code"] == "SEQUENCE_IMPOSSIBLE"):
                assert datetime.strptime(row[c], fb).strftime("%Y-%m-%d") == true


def test_versions(dirs):
    legacy, key = dirs["one"]
    cases = [
        ("erp_order_lines.csv", "key_order_lines.csv", settings.SOURCE_A_DATE_FORMAT),
        ("warehouse_dispatch.csv", "key_dispatch.csv", settings.SOURCE_B_DATE_FORMAT),
    ]
    for export, keyfile, fmt in cases:
        rows, keys = read_csv(legacy / export), read_csv(key / keyfile)
        latest = {}
        for row, k in zip(rows, keys):
            if k["version_rank"] == "0":
                latest[k["record_uid"]] = datetime.strptime(row["last_updated"], fmt)
        assert {k["record_uid"] for k in keys} == set(latest)
        for row, k in zip(rows, keys):
            if k["duplicate_kind"] == "stale":
                assert k["version_rank"] == "1"
                assert datetime.strptime(row["last_updated"], fmt) < latest[k["record_uid"]]


def test_sequence_impossible_rows(dirs):
    legacy, key = dirs["one"]
    fb = settings.SOURCE_B_DATE_FORMAT
    rows = read_csv(legacy / "warehouse_dispatch.csv")
    keys = read_csv(key / "key_dispatch.csv")
    seq = [r for r, k in zip(rows, keys) if k["fault_code"] == "SEQUENCE_IMPOSSIBLE"]
    assert seq
    for row in seq:
        delivered = datetime.strptime(row["delivered_date"], fb)
        assert delivered < datetime.strptime(row["handover_date"], fb)


def test_amount_styles(dirs):
    legacy, key = dirs["one"]
    allowed = re.compile("^[0-9,. ₹Rs]+$")
    rows = read_csv(legacy / "erp_order_lines.csv")
    keys = read_csv(key / "key_order_lines.csv")
    for row, k in zip(rows, keys):
        assert allowed.match(row["freight_inr"])
        if k["fault_code"] == "AMOUNT_JUNK":
            assert row["unit_price_inr"] in ("TBD", "N/A", "--")
        else:
            assert allowed.match(row["unit_price_inr"])
