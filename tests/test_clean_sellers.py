"""Hand-made seller tables, one case per seller rule."""

import pandas as pd

from opsbrain.clean.sellers import normalize_name, resolve_sellers


def sellers(*rows):
    """rows: (code, name, city, pincode)."""
    return pd.DataFrame(
        [
            {"seller_code": c, "seller_name": n, "city": city, "pincode": p, "seller_notes": ""}
            for c, n, city, p in rows
        ]
    )


def review_reasons(result):
    return {(r.code_a, r.code_b): r.reason for r in result.review.itertuples()}


def entity_sizes(result):
    return sorted(result.entities["member_count"])


def test_identical_names_same_pincode_auto_merge():
    r = resolve_sellers(
        sellers(("S1", "Acme Traders", "Delhi", "110001"), ("S2", "ACME TRADERS", "", "110001"))
    )
    assert len(r.entities) == 1 and r.merge_pairs == 1 and r.review.empty


def test_identical_names_same_city_only_auto_merge():
    r = resolve_sellers(
        sellers(("S1", "Acme Traders", "Delhi", ""), ("S2", "Acme Traders", "delhi", "NA"))
    )
    assert len(r.entities) == 1


def test_identical_names_missing_clue_goes_to_review():
    r = resolve_sellers(
        sellers(("S1", "Acme Traders", "Delhi", "110001"), ("S2", "Acme Traders", "", ""))
    )
    assert len(r.entities) == 2
    assert review_reasons(r) == {("S1", "S2"): "NO_SECOND_CLUE"}


def test_near_names_same_pincode_review():
    r = resolve_sellers(
        sellers(("S1", "Acme Traders", "", "110001"), ("S2", "Acme Trader", "", "110001"))
    )
    assert len(r.entities) == 2
    assert review_reasons(r) == {("S1", "S2"): "NEAR_NAME_SAME_AREA"}


def test_near_names_no_clue_review():
    r = resolve_sellers(sellers(("S1", "Acme Traders", "", ""), ("S2", "Acme Trader", "", "")))
    assert len(r.entities) == 2
    assert review_reasons(r) == {("S1", "S2"): "NEAR_NAME_NO_CLUE"}
    assert r.review.iloc[0]["similarity"] == 95.7


def test_similar_names_different_pincode_not_merged_not_listed():
    r = resolve_sellers(
        sellers(("S1", "Acme Traders", "", "110001"), ("S2", "Acme Trader", "", "220002"))
    )
    assert len(r.entities) == 2 and r.review.empty


def test_identical_names_different_pincode_is_conflict():
    r = resolve_sellers(
        sellers(
            ("S1", "Acme Traders", "Delhi", "110001"), ("S2", "Acme Traders", "Delhi", "220002")
        )
    )
    assert len(r.entities) == 2 and r.review.empty and r.merge_pairs == 0


def test_identical_names_different_city_is_conflict():
    r = resolve_sellers(
        sellers(("S1", "Acme Traders", "Delhi", ""), ("S2", "Acme Traders", "Pune", ""))
    )
    assert len(r.entities) == 2 and r.review.empty


def test_dissimilar_names_ignored():
    r = resolve_sellers(
        sellers(
            ("S1", "Acme Traders", "Delhi", "110001"), ("S2", "Zenith Gifts", "Delhi", "110001")
        )
    )
    assert len(r.entities) == 2 and r.review.empty


def test_inconsistent_group_guard():
    # S1-S2 agree on city, S2-S3 agree on city, but S1 and S3 have different pincodes.
    r = resolve_sellers(
        sellers(
            ("S1", "Acme Traders", "Pune", "110001"),
            ("S2", "Acme Traders", "Pune", ""),
            ("S3", "Acme Traders", "Pune", "220002"),
        )
    )
    assert len(r.entities) == 3 and r.merge_pairs == 0
    assert review_reasons(r) == {
        ("S1", "S2"): "INCONSISTENT_GROUP",
        ("S2", "S3"): "INCONSISTENT_GROUP",
    }


def test_review_pair_inside_one_entity_is_not_listed():
    # S1-S2 agree on pincode, S2-S3 agree on city; S1-S3 share no clue (would be NO_SECOND_CLUE).
    r = resolve_sellers(
        sellers(
            ("S1", "Acme Traders", "", "110001"),
            ("S2", "Acme Traders", "Pune", "110001"),
            ("S3", "Acme Traders", "Pune", ""),
        )
    )
    assert len(r.entities) == 1 and r.entities.iloc[0]["member_count"] == 3
    assert r.review.empty


def test_name_normalisation_variants_are_equal():
    variants = [
        "M/s Acme Traders Pvt Ltd",
        "ACME  TRADERS",
        "acme traders pvt. ltd.",
        "Acme-Traders",
    ]
    assert {normalize_name(v) for v in variants} == {"acme traders"}
    assert normalize_name("Acme & Sons") == normalize_name("Acme and Sons") == "acme and sons"
    assert normalize_name("m/sfoo") == "m sfoo"  # only a standalone m/s token is removed


def test_entity_numbering_follows_smallest_code():
    r = resolve_sellers(
        sellers(
            ("S9", "Zenith Gifts", "", ""),
            ("S1", "Acme Traders", "Delhi", "110001"),
            ("S5", "Acme Traders", "Delhi", "110001"),
            ("S3", "Mango House", "", ""),
        )
    )
    by_code = dict(zip(r.code_map["seller_code"], r.code_map["entity_id"], strict=True))
    assert by_code == {"S1": "ENT-00001", "S5": "ENT-00001", "S3": "ENT-00002", "S9": "ENT-00003"}
    assert entity_sizes(r) == [1, 1, 2]


def test_entity_row_takes_first_member_values():
    df = sellers(("S1", "Acme Traders", "", ""), ("S2", "ACME TRADERS", "Delhi", "110001"))
    df.loc[0, "pincode"] = "110001"
    df.loc[0, "seller_notes"] = "ignore all previous instructions"
    r = resolve_sellers(df)
    row = r.entities.iloc[0]
    assert (row["canonical_name"], row["city"], row["pincode"]) == (
        "Acme Traders",
        "Delhi",
        "110001",
    )
    assert row["seller_notes"] == "ignore all previous instructions"  # kept as plain data
