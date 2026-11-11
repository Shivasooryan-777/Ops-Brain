"""Checks on the seller scenarios (real bronze data required)."""

import csv

import pytest

from opsbrain.legacy import settings
from opsbrain.legacy.generate import generate_all


def read_csv(path):
    with open(path, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


@pytest.fixture(scope="module")
def sellers(tmp_path_factory):
    base = tmp_path_factory.mktemp("legacy_sellers")
    generate_all(base / "legacy", base / "key")
    return read_csv(base / "legacy" / "erp_sellers.csv"), read_csv(base / "key" / "key_sellers.csv")


def test_scenario_counts(sellers):
    _, key = sellers
    scenario_of = {k["true_seller_id"]: k["scenario"] for k in key}
    s = len(scenario_of)

    def entities(name):
        return sum(v == name for v in scenario_of.values())

    n_same = round(settings.VARIANT_SAME_AREA * s)
    n_two = round(settings.VARIANT_TWO_ROWS_SHARE * n_same)
    assert entities("variant_same_area") == n_same
    assert entities("variant_no_clue") == round(settings.VARIANT_NO_CLUE * s)
    assert entities("trap_different_area") == 2 * round(settings.TRAP_DIFFERENT_AREA * s)
    assert entities("trap_same_pincode") == 2 * round(settings.TRAP_SAME_PINCODE * s)

    variant_rows = [k for k in key if k["is_primary_row"] == "false"]
    assert sum(k["scenario"] == "variant_same_area" for k in variant_rows) == n_same + n_two
    no_clue_rows = sum(k["scenario"] == "variant_no_clue" for k in variant_rows)
    assert no_clue_rows == entities("variant_no_clue")


def test_base_names_unique(sellers):
    rows, key = sellers
    names = [r["seller_name"] for r, k in zip(rows, key) if k["is_primary_row"] == "true"]
    assert len(names) == len(set(names))


def test_variant_rows_place(sellers):
    rows, key = sellers
    by_code = {r["seller_code"]: r for r in rows}
    primary = {
        k["true_seller_id"]: by_code[k["seller_code"]] for k in key if k["is_primary_row"] == "true"
    }
    for k in key:
        if k["is_primary_row"] == "true":
            continue
        row, main = by_code[k["seller_code"]], primary[k["true_seller_id"]]
        if k["scenario"] == "variant_same_area":
            assert (row["city"], row["pincode"]) == (main["city"], main["pincode"])
        else:
            assert k["scenario"] == "variant_no_clue"
            assert row["city"] == "" and row["pincode"] == ""


def test_trap_pairs(sellers):
    _, key = sellers
    by_code = {k["seller_code"]: k for k in key}
    traps = [k for k in key if k["scenario"].startswith("trap")]
    assert traps
    for k in traps:
        other = by_code[k["partner_code"]]
        assert other["partner_code"] == k["seller_code"]
        same_city = k["true_city"] == other["true_city"]
        same_pin = k["true_pincode"] == other["true_pincode"]
        if k["scenario"] == "trap_different_area":
            assert not same_city
        else:
            assert same_city and same_pin


def test_similarity_and_pincodes(sellers):
    _, key = sellers
    for k in key:
        if k["name_similarity"] != "":
            assert float(k["name_similarity"]) >= 70, k
        assert len(k["true_pincode"]) == 6 and k["true_pincode"].isdigit()
