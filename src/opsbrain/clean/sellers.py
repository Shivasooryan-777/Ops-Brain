"""Seller identity resolution (business rule 6.7).

Similar names alone are NEVER enough to merge two sellers. A second clue (same
pincode or same city) must agree. A wrong merge is worse than a missed one, so
doubtful pairs go to a human review list and are NOT merged.
"""

import itertools
import re
from typing import NamedTuple

import numpy as np
import pandas as pd
from rapidfuzz import fuzz, process

from opsbrain.clean import settings
from opsbrain.clean.parsers import normalize_pincode

ENTITY_COLUMNS = [
    "entity_id",
    "canonical_name",
    "normalized_name",
    "city",
    "pincode",
    "member_count",
    "seller_notes",
]
CODE_MAP_COLUMNS = ["seller_code", "entity_id"]
REVIEW_COLUMNS = [
    "code_a",
    "code_b",
    "normalized_name_a",
    "normalized_name_b",
    "similarity",
    "reason",
    "pincode_a",
    "pincode_b",
    "city_a",
    "city_b",
]


class SellerResult(NamedTuple):
    """What resolve_sellers returns."""

    entities: pd.DataFrame  # silver_sellers: one row per entity
    code_map: pd.DataFrame  # seller_code -> entity_id
    review: pd.DataFrame  # seller_review_list
    merge_pairs: int  # how many AUTO_MERGE pairs ended up inside one entity


def normalize_name(name: str) -> str:
    """Make seller names comparable: case, ampersand, M/s, punctuation, spaces and Pvt Ltd."""
    text = name.casefold().replace("&", " and ")
    text = re.sub(r"^\s*m/s(?![a-z0-9])", " ", text)  # a leading "m/s" token
    # Every character that is not a letter, digit or space becomes a space.
    text = "".join(ch if ch.isalnum() else " " for ch in text)
    text = " ".join(text.split())
    if text == "pvt ltd" or text.endswith(" pvt ltd"):
        text = text[: -len("pvt ltd")]
    return text.strip()


def _clues(row: dict) -> tuple:
    """A seller row's two second-clues: (valid pincode or None, city casefolded or None)."""
    pincode, _valid = normalize_pincode(row["pincode"])
    city = row["city"].casefold().strip() or None
    return pincode, city


def _conflict(clues_a: tuple, clues_b: tuple) -> bool:
    """True if both have a pincode and they differ, or both have a city and they differ."""
    for a, b in zip(clues_a, clues_b, strict=True):
        if a is not None and b is not None and a != b:
            return True
    return False


def _agree(clues_a: tuple, clues_b: tuple) -> bool:
    """True if both have a pincode and they match, or both have a city and they match."""
    for a, b in zip(clues_a, clues_b, strict=True):
        if a is not None and b is not None and a == b:
            return True
    return False


def _classify(names_equal: bool, agree: bool) -> str:
    """The outcome for a pair that has no CONFLICT (names are already >= the candidate score)."""
    if names_equal:
        return "AUTO_MERGE" if agree else "NO_SECOND_CLUE"
    return "NEAR_NAME_SAME_AREA" if agree else "NEAR_NAME_NO_CLUE"


def _find_candidate_pairs(names: list) -> list:
    """All (i, j, score) with i < j whose name similarity is at least the candidate threshold."""
    if len(names) < 2:
        return []
    scores = process.cdist(
        names,
        names,
        scorer=fuzz.ratio,
        processor=None,
        score_cutoff=settings.NAME_SIMILARITY_CANDIDATE,
        dtype=np.float64,
        workers=1,
    )
    upper = np.triu(scores >= settings.NAME_SIMILARITY_CANDIDATE, k=1)
    return [(int(i), int(j), float(scores[i, j])) for i, j in np.argwhere(upper)]


class _UnionFind:
    """Tiny union-find: groups items that are connected by AUTO_MERGE pairs."""

    def __init__(self, items):
        self.parent = {item: item for item in items}

    def find(self, item):
        while self.parent[item] != item:
            self.parent[item] = self.parent[self.parent[item]]
            item = self.parent[item]
        return item

    def union(self, a, b):
        root_a, root_b = self.find(a), self.find(b)
        if root_a != root_b:
            self.parent[max(root_a, root_b)] = min(root_a, root_b)


def resolve_sellers(dataframe: pd.DataFrame) -> SellerResult:
    """Group seller rows into entities. See the module doc and docs/cleaning_rules.md."""
    rows = dataframe.sort_values("seller_code", kind="stable").to_dict("records")
    rows = [{k: ("" if v is None else str(v)) for k, v in row.items()} for row in rows]
    names = [normalize_name(row["seller_name"]) for row in rows]
    clues = [_clues(row) for row in rows]
    codes = [row["seller_code"] for row in rows]

    # 1. Classify every candidate pair.
    pairs = []  # dicts: i, j, similarity, outcome
    for i, j, score in _find_candidate_pairs(names):
        if _conflict(clues[i], clues[j]):
            continue  # different pincode or city: never merged, not listed
        outcome = _classify(names[i] == names[j], _agree(clues[i], clues[j]))
        pairs.append({"i": i, "j": j, "similarity": score, "outcome": outcome})

    # 2. Connect AUTO_MERGE pairs into groups (the root is always the smallest index = code).
    union = _UnionFind(range(len(rows)))
    for pair in pairs:
        if pair["outcome"] == "AUTO_MERGE":
            union.union(pair["i"], pair["j"])
    groups = {}
    for index in range(len(rows)):
        groups.setdefault(union.find(index), []).append(index)

    # 3. Safety guard: a group that contains a conflicting pair is not merged at all.
    bad_roots = set()
    for root, members in groups.items():
        if any(_conflict(clues[a], clues[b]) for a, b in itertools.combinations(members, 2)):
            bad_roots.add(root)
    for pair in pairs:
        if pair["outcome"] == "AUTO_MERGE" and union.find(pair["i"]) in bad_roots:
            pair["outcome"] = "INCONSISTENT_GROUP"
    entity_of = {}  # row index -> entity key
    for root, members in groups.items():
        for index in members:
            entity_of[index] = index if root in bad_roots else root

    # 4. Number the entities by their smallest seller_code (rows are sorted by code already).
    entity_ids = {}
    for index in range(len(rows)):
        key = entity_of[index]
        if key not in entity_ids:
            entity_ids[key] = f"ENT-{len(entity_ids) + 1:05d}"

    entities, code_map = _build_entity_tables(rows, codes, names, entity_of, entity_ids)
    review = _build_review_list(codes, names, clues, pairs, entity_of)
    merged = sum(
        1 for p in pairs if p["outcome"] == "AUTO_MERGE" and entity_of[p["i"]] == entity_of[p["j"]]
    )
    return SellerResult(entities, code_map, review, merged)


def _build_entity_tables(rows, codes, names, entity_of, entity_ids):
    """silver_sellers (one row per entity) and seller_code_map (one row per input row)."""
    members_of = {}
    for index in range(len(rows)):
        members_of.setdefault(entity_of[index], []).append(index)  # already in code order
    entity_rows = []
    for key, members in members_of.items():
        first = members[0]  # the member with the smallest seller_code
        valid = [p for p, ok in (normalize_pincode(rows[m]["pincode"]) for m in members) if ok]
        cities = [rows[m]["city"] for m in members if rows[m]["city"]]
        entity_rows.append(
            {
                "entity_id": entity_ids[key],
                "canonical_name": rows[first]["seller_name"],
                "normalized_name": names[first],
                "city": cities[0] if cities else None,
                "pincode": valid[0] if valid else None,
                "member_count": len(members),
                # UNTRUSTED TEXT: copied as data, never treated as instructions.
                "seller_notes": rows[first]["seller_notes"],
            }
        )
    map_rows = [
        {"seller_code": codes[i], "entity_id": entity_ids[entity_of[i]]} for i in range(len(rows))
    ]
    return (
        pd.DataFrame(entity_rows, columns=ENTITY_COLUMNS),
        pd.DataFrame(map_rows, columns=CODE_MAP_COLUMNS),
    )


def _build_review_list(codes, names, clues, pairs, entity_of) -> pd.DataFrame:
    """Pairs a human should look at. Pairs already inside one entity are not listed."""
    review_rows = []
    for pair in pairs:
        i, j = pair["i"], pair["j"]
        if pair["outcome"] == "AUTO_MERGE" or entity_of[i] == entity_of[j]:
            continue
        review_rows.append(
            {
                "code_a": codes[i],
                "code_b": codes[j],
                "normalized_name_a": names[i],
                "normalized_name_b": names[j],
                "similarity": round(pair["similarity"], 1),
                "reason": pair["outcome"],
                "pincode_a": clues[i][0],
                "pincode_b": clues[j][0],
                "city_a": clues[i][1],
                "city_b": clues[j][1],
            }
        )
    return pd.DataFrame(review_rows, columns=REVIEW_COLUMNS)
