"""Seller master for the legacy ERP export, plus the seller side of the answer key."""

import random

from rapidfuzz import fuzz, utils

from opsbrain.legacy import settings
from opsbrain.legacy.pools import (
    BENIGN_SELLER_NOTES,
    BUSINESS_WORDS,
    CITIES,
    NEAR_SUFFIX,
    PREFIXES,
    SUFFIXES,
)


def similarity(a: str, b: str) -> float:
    """How alike two names are, 0 to 100 (RapidFuzz ratio after lower-casing and cleaning)."""
    return round(fuzz.ratio(a, b, processor=utils.default_process), 1)


def _make_pincode(rng: random.Random, prefix: str) -> str:
    """A synthetic 6-digit pincode: the city's 3-digit prefix plus 3 random digits."""
    return prefix + f"{rng.randrange(1000):03d}"


def _name_variants(base: str, suffix: str, rng: random.Random) -> list[str]:
    """Ways the old ERP might write the same business name (never equal to the base name)."""
    first = base.split(" ")[0]
    options = [
        base.upper(),
        "M/s " + base,
        base + " Pvt Ltd",
        base + ".",
        base.replace(" ", "  "),
    ]
    # Swap two adjacent different letters inside the first word.
    spots = [i for i in range(len(first) - 1) if first[i] != first[i + 1]]
    if spots:
        i = rng.choice(spots)
        swapped = first[:i] + first[i + 1] + first[i] + first[i + 2 :]
        options.append(swapped + base[len(first) :])
    if suffix == "& Sons":
        options.append(base[: -len("& Sons")] + "and Sons")
    return [o for o in options if o != base]


def _plan_scenarios(ids: list[str], seed: int) -> dict:
    """Decide which seller gets which scenario. Returns counts and the chosen sellers."""
    s = len(ids)
    n_same = round(settings.VARIANT_SAME_AREA * s)
    n_two = round(settings.VARIANT_TWO_ROWS_SHARE * n_same)
    n_noclue = round(settings.VARIANT_NO_CLUE * s)
    n_diff = round(settings.TRAP_DIFFERENT_AREA * s)
    n_samepin = round(settings.TRAP_SAME_PINCODE * s)

    order = list(ids)
    random.Random(f"{seed}|sellers").shuffle(order)
    pos = 0

    def take(n):
        nonlocal pos
        chosen = order[pos : pos + n]
        pos += n
        return chosen

    same = take(n_same)
    noclue = take(n_noclue)
    diff_pairs = [tuple(take(2)) for _ in range(n_diff)]
    pin_pairs = [tuple(take(2)) for _ in range(n_samepin)]
    reserve = order[pos:]  # sellers with no scenario, usable to re-pick an X
    return {
        "same": same,
        "two_rows": set(same[:n_two]),
        "noclue": noclue,
        "diff_pairs": diff_pairs,
        "pin_pairs": pin_pairs,
        "reserve": reserve,
    }


def _assign_names(ids: list[str], plan: dict, seed: int) -> dict:
    """Give every seller a unique base name (prefix, word, suffix). Y sellers copy X's name."""
    y_ids = {p[1] for p in plan["diff_pairs"] + plan["pin_pairs"]}
    combos = [(p, b, s) for p in PREFIXES for b in BUSINESS_WORDS for s in SUFFIXES]
    random.Random(f"{seed}|names").shuffle(combos)
    parts = {}
    for sid, combo in zip([i for i in ids if i not in y_ids], combos):
        parts[sid] = combo
    names = {f"{p} {b} {s}" for p, b, s in parts.values()}

    # Y gets X's name with the suffix replaced by its near form.
    # Re-pick X from the reserve if that name already belongs to someone else.
    for pairs in (plan["diff_pairs"], plan["pin_pairs"]):
        for k, (x, y) in enumerate(pairs):
            while True:
                p, b, s = parts[x]
                y_name = f"{p} {b} {NEAR_SUFFIX[s]}"
                if y_name not in names:
                    break
                x = plan["reserve"].pop(0)
            pairs[k] = (x, y)
            parts[y] = (p, b, NEAR_SUFFIX[s])
            names.add(y_name)
    return parts


def build_sellers(seller_ids, seed: int = settings.SEED):
    """Build the seller export rows and key rows.

    Returns (export_rows, key_rows, codes_by_seller, entity_info).
    """
    ids = sorted(seller_ids)
    plan = _plan_scenarios(ids, seed)
    parts = _assign_names(ids, plan, seed)
    base_name = {}
    for sid, (p, b, s) in parts.items():
        base_name[sid] = f"{p} {b} {s}"
    suffix_of = {sid: parts[sid][2] for sid in ids}

    # Scenario per seller, and trap partners (X <-> Y).
    scenario = {sid: "none" for sid in ids}
    partner = {}
    for sid in plan["same"]:
        scenario[sid] = "variant_same_area"
    for sid in plan["noclue"]:
        scenario[sid] = "variant_no_clue"
    for name, pairs in (("trap_different_area", plan["diff_pairs"]),
                        ("trap_same_pincode", plan["pin_pairs"])):  # fmt: skip
        for x, y in pairs:
            scenario[x] = scenario[y] = name
            partner[x], partner[y] = y, x

    # Each seller's real (synthetic) city and pincode.
    place = {}
    for sid in ids:
        rng = random.Random(f"{seed}|seller|{sid}")
        city, _state, prefix = rng.choice(CITIES)
        place[sid] = (city, _make_pincode(rng, prefix))
    for pairs, same_pin in ((plan["diff_pairs"], False), (plan["pin_pairs"], True)):
        for x, y in pairs:
            if same_pin:
                place[y] = place[x]
            else:
                rng = random.Random(f"{seed}|seller|{y}|area")
                city, _state, prefix = rng.choice([c for c in CITIES if c[0] != place[x][0]])
                place[y] = (city, _make_pincode(rng, prefix))

    # Primary codes SLR-00001... in sorted order.
    codes = {sid: [f"SLR-{n:05d}"] for n, sid in enumerate(ids, start=1)}
    primary = {sid: codes[sid][0] for sid in ids}

    # Rows: (code, name, city, pincode, sid, is_primary)
    rows = [(primary[sid], base_name[sid], *place[sid], sid, True) for sid in ids]
    next_num = len(ids) + 1
    for sid in ids:
        if scenario[sid] not in ("variant_same_area", "variant_no_clue"):
            continue
        rng = random.Random(f"{seed}|seller|{sid}|variant")
        options = _name_variants(base_name[sid], suffix_of[sid], rng)
        count = 2 if sid in plan["two_rows"] else 1
        for name in rng.sample(options, count):
            code = f"SLR-{next_num:05d}"
            next_num += 1
            codes[sid].append(code)
            if scenario[sid] == "variant_no_clue":
                rows.append((code, name, "", "", sid, False))
            else:
                rows.append((code, name, *place[sid], sid, False))

    export_rows, key_rows = [], []
    for code, name, city, pin, sid, is_primary in rows:
        note_rng = random.Random(f"{seed}|seller_note|{code}")
        note = ""
        if note_rng.random() < settings.SELLER_NOTE_SHARE:
            note = note_rng.choice(BENIGN_SELLER_NOTES)
        export_rows.append(
            {
                "seller_code": code,
                "seller_name": name,
                "city": city,
                "pincode": pin,
                "seller_notes": note,
            }
        )
        sim, partner_code = "", ""
        if sid in partner:
            partner_code = primary[partner[sid]]
            sim = similarity(name, base_name[partner[sid]])
        elif not is_primary:
            sim = similarity(name, base_name[sid])
        key_rows.append(
            {
                "seller_code": code,
                "true_seller_id": sid,
                "scenario": scenario[sid],
                "is_primary_row": "true" if is_primary else "false",
                "partner_code": partner_code,
                "name_similarity": sim,
                "true_city": place[sid][0],
                "true_pincode": place[sid][1],
            }
        )

    # Shuffle export and key together so they stay in the same order.
    order = list(range(len(export_rows)))
    random.Random(f"{seed}|sellers_rows").shuffle(order)
    export_rows = [export_rows[i] for i in order]
    key_rows = [key_rows[i] for i in order]
    info = {"scenario": scenario, "n_two_rows": len(plan["two_rows"])}
    return export_rows, key_rows, codes, info
