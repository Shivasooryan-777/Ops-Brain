"""Source B: the old warehouse dispatch export, plus its answer key."""

import random
from datetime import date, timedelta

from opsbrain.legacy import settings
from opsbrain.legacy.order_lines import impossible_date_parts, parse_ts, pick_fault_rows
from opsbrain.legacy.pools import COURIER_STATUS_VARIANTS, MONTH_ABBR

SOURCE_B_COLUMNS = [
    "awb_no", "order_ref", "handover_date", "promised_date", "delivered_date",
    "courier_status", "last_updated",
]  # fmt: skip
DATE_CELLS = ["handover_date", "promised_date", "delivered_date"]


def fmt_b(d) -> str:
    """Source B declared format: DD/MM/YYYY ('' for no date)."""
    return d.strftime(settings.SOURCE_B_DATE_FORMAT) if d else ""


def wrong_format_b(d: date, rng: random.Random) -> str:
    """A date written in a format that is NOT the declared one."""
    choices = [
        f"{d.year}-{d.month:02d}-{d.day:02d}",
        f"{d.day:02d}-{d.month:02d}-{d.year}",
        f"{d.day:02d}.{d.month:02d}.{d.year}",
        f"{d.day} {MONTH_ABBR[d.month - 1]} {d.year}",
    ]
    return rng.choice(choices)


def impossible_b(d: date, rng: random.Random) -> str:
    """Declared format, but not a real calendar date."""
    day, month, year = impossible_date_parts(d.year, d.month, d.day, rng)
    return f"{day:02d}/{month:02d}/{year}"


def _to_date(text):
    """Bronze timestamp text to a date (None if blank)."""
    stamp = parse_ts(text)
    return stamp.date() if stamp else None


def load_base_rows(con) -> list[dict]:
    """Orders that have a carrier hand-over date, sorted by order_id."""
    sql = (
        "SELECT order_id, order_delivered_carrier_date, order_estimated_delivery_date, "
        f"order_delivered_customer_date FROM {settings.ORDERS_TABLE} "
        "WHERE order_delivered_carrier_date IS NOT NULL AND order_delivered_carrier_date <> '' "
        "ORDER BY order_id"
    )
    rows = []
    for order_id, carrier, promised, delivered in con.execute(sql).fetchall():
        rows.append(
            {
                "order_id": order_id,
                "handover": _to_date(carrier),
                "promised": _to_date(promised),
                "delivered": _to_date(delivered),
            }
        )
    return rows


def _awb_numbers(rows, seed) -> dict:
    """A unique 'AWB' + 10 digit number per order; re-draw on a clash."""
    used, result = set(), {}
    for r in rows:
        counter = 0
        while True:
            tag = f"{seed}|awb|{r['order_id']}" + (f"|{counter}" if counter else "")
            awb = "AWB" + f"{random.Random(tag).randrange(10**10):010d}"
            if awb not in used:
                break
            counter += 1
        used.add(awb)
        result[r["order_id"]] = awb
    return result


def _status_text(delivered, rng) -> str:
    kind = "delivered" if delivered else "in_transit"
    return rng.choice(COURIER_STATUS_VARIANTS[kind])


def _apply_fault(code, out, r, seed):
    """Damage the export row according to the fault code."""
    rng = random.Random(f"{seed}|fault|B|{code}|{r['order_id']}")
    if code in ("DATE_FORMAT", "DATE_IMPOSSIBLE"):
        filled = [c for c in DATE_CELLS if out[c] != ""]
        cell = rng.choice(filled)
        true_date = r[{"handover_date": "handover", "promised_date": "promised",
                       "delivered_date": "delivered"}[cell]]  # fmt: skip
        make = wrong_format_b if code == "DATE_FORMAT" else impossible_b
        out[cell] = make(true_date, rng)
    elif code == "SEQUENCE_IMPOSSIBLE":
        out["delivered_date"] = fmt_b(r["handover"] - timedelta(days=rng.randint(1, 5)))
    elif code == "ORDER_REF_BLANK":
        out["order_ref"] = ""


def build_dispatch(base_rows, seed: int = settings.SEED):
    """Build Source B export rows and key rows. Returns (export_rows, key_rows, info)."""
    n = len(base_rows)
    awb = _awb_numbers(base_rows, seed)
    built = []
    for r in base_rows:
        rng = random.Random(f"{seed}|courier|{r['order_id']}")
        out = {
            "awb_no": awb[r["order_id"]],
            "order_ref": r["order_id"],
            "handover_date": fmt_b(r["handover"]),
            "promised_date": fmt_b(r["promised"]),
            "delivered_date": fmt_b(r["delivered"]),
            "courier_status": _status_text(r["delivered"], rng),
            "last_updated": fmt_b(r["delivered"] or r["handover"]),
        }
        truth = {
            "record_uid": r["order_id"],
            "true_order_id": r["order_id"],
            "true_handover_date": r["handover"].isoformat(),
            "true_promised_date": r["promised"].isoformat() if r["promised"] else "",
            "true_delivered_date": r["delivered"].isoformat() if r["delivered"] else "",
            "true_courier_status": "delivered" if r["delivered"] else "in_transit",
        }
        built.append((out, truth))

    # SEQUENCE_IMPOSSIBLE only makes sense where both handover and delivered dates exist.
    both = {i for i, r in enumerate(base_rows) if r["delivered"]}
    faults = pick_fault_rows(
        random.Random(f"{seed}|faults|B"), n, settings.FAULT_RATES_B, {"SEQUENCE_IMPOSSIBLE": both}
    )
    for i, code in faults.items():
        _apply_fault(code, built[i][0], base_rows[i], seed)

    # Duplicates come from fault-free rows only.
    dup_rng = random.Random(f"{seed}|dups|B")
    clean = [i for i in range(n) if i not in faults]
    n_exact = round(settings.DUP_RATES_B["exact"] * n)
    n_stale = round(settings.DUP_RATES_B["stale"] * n)
    exact_idx = dup_rng.sample(clean, n_exact)
    used = set(exact_idx)
    stale_pool = [
        i
        for i in clean
        if i not in used
        and base_rows[i]["delivered"]
        and base_rows[i]["handover"] < base_rows[i]["delivered"]
    ]
    if len(stale_pool) < n_stale:
        raise RuntimeError(
            f"STOP: only {len(stale_pool)} rows can have a stale copy, need {n_stale}"
        )
    stale_idx = dup_rng.sample(stale_pool, n_stale)

    items = [(built[i][0], built[i][1], 0, "none", faults.get(i, "")) for i in range(n)]
    for i in exact_idx:
        items.append((dict(built[i][0]), built[i][1], 0, "exact", ""))
    for i in stale_idx:
        old = dict(built[i][0])
        rng = random.Random(f"{seed}|stale_status|B|{base_rows[i]['order_id']}")
        old["delivered_date"] = ""
        old["courier_status"] = rng.choice(COURIER_STATUS_VARIANTS["in_transit"])
        old["last_updated"] = old["handover_date"]
        items.append((old, built[i][1], 1, "stale", ""))
    random.Random(f"{seed}|rows|B").shuffle(items)

    export_rows, key_rows = [], []
    for number, (out, truth, rank, kind, fault) in enumerate(items, start=1):
        export_rows.append(out)
        key = {"source_row_number": number}
        key.update(truth)
        key.update({"version_rank": rank, "duplicate_kind": kind, "fault_code": fault})
        key_rows.append(key)
    return export_rows, key_rows, {"base_rows": n}
