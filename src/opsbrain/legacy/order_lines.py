"""Source A: the old ERP order-line export, plus its answer key."""

import random
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal

from opsbrain.legacy import settings
from opsbrain.legacy.pools import (
    AMOUNT_JUNK_VALUES,
    CITIES,
    MONTH_ABBR,
    PAYMENT_VARIANTS,
    STATUS_JUNK_VALUES,
    STATUS_VARIANTS,
)

SOURCE_A_COLUMNS = [
    "invoice_no", "order_ref", "line_no", "product_ref", "seller_code", "order_date",
    "last_updated", "status_text", "payment_mode", "customer_pincode", "unit_price_inr",
    "freight_inr",
]  # fmt: skip

BRONZE_TS = "%Y-%m-%d %H:%M:%S"


# ---------- small shared helpers (also used by dispatch.py) ----------


def parse_ts(text):
    """Parse a bronze timestamp like '2017-10-02 10:56:33'. Blank or NULL gives None."""
    if text is None or text == "":
        return None
    return datetime.strptime(text, BRONZE_TS)


def pick_fault_rows(rng, n_rows, rates, allowed=None):
    """Choose rows for each fault. Each row gets at most one fault.

    Exactly round(rate x n_rows) distinct rows are chosen per fault code.
    `allowed` maps a fault code to the set of row positions it may use (default: any).
    Returns {row position: fault code}.
    """
    remaining = list(range(n_rows))
    assigned = {}
    for code, rate in rates.items():
        count = round(rate * n_rows)
        pool = remaining
        if allowed and code in allowed:
            pool = [i for i in remaining if i in allowed[code]]
        if len(pool) < count:
            raise RuntimeError(f"STOP: only {len(pool)} rows can take fault {code}, need {count}")
        for i in rng.sample(pool, count):
            assigned[i] = code
        remaining = [i for i in remaining if i not in assigned]
    return assigned


def impossible_date_parts(true_year, true_month, true_day, rng):
    """A (day, month, year) that is NOT a real calendar date."""
    kind = rng.choice(["day31_short_month", "day31_feb", "day29_feb", "month13", "day00"])
    if kind == "day31_short_month":
        return 31, rng.choice([4, 6, 9, 11]), true_year
    if kind == "day31_feb":
        return 31, 2, true_year
    if kind == "day29_feb":
        leap = true_year % 4 == 0 and (true_year % 100 != 0 or true_year % 400 == 0)
        return 29, 2, true_year + 1 if leap else true_year  # a non-leap year
    if kind == "month13":
        return true_day, 13, true_year
    return 0, true_month, true_year


def pincode_for(seed, customer_id):
    """A synthetic valid 6-digit pincode for a customer (same customer, same pincode)."""
    rng = random.Random(f"{seed}|cust|{customer_id}")
    _city, _state, prefix = rng.choice(CITIES)
    return prefix + f"{rng.randrange(1000):03d}"


# ---------- money ----------


def to_inr(value_text) -> Decimal:
    """Convert a BRL amount (text) to INR with the fixed rate, 2 places, ROUND_HALF_UP."""
    return (Decimal(value_text) * settings.BRL_TO_INR).quantize(Decimal("0.01"), ROUND_HALF_UP)


def indian_grouping(int_text: str) -> str:
    """Group digits the Indian way: 123456 becomes 1,23,456."""
    if len(int_text) <= 3:
        return int_text
    head, tail = int_text[:-3], int_text[-3:]
    groups = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    if head:
        groups.insert(0, head)
    return ",".join(groups + [tail])


def format_amount(value: Decimal, rng: random.Random) -> str:
    """Write an INR amount in one randomly chosen style."""
    int_text, frac = f"{value:.2f}".split(".")
    styles = ["plain", "rupee", "rs_indian"]
    if frac[1] == "0":
        styles.append("one_decimal")
    style = rng.choice(styles)
    if style == "plain":
        return f"{value:.2f}"
    if style == "rupee":
        return f"₹{value:,.2f}"
    if style == "rs_indian":
        return f"Rs. {indian_grouping(int_text)}.{frac}"
    return f"{value:.1f}"


# ---------- dates ----------


def fmt_a(dt: datetime) -> str:
    """Source A declared format: DD-MM-YYYY HH:MM."""
    return dt.strftime(settings.SOURCE_A_DATE_FORMAT)


def wrong_format_a(dt: datetime, rng: random.Random) -> str:
    """A date written in a format that is NOT the declared one."""
    hour12 = dt.hour % 12 or 12
    ampm = "AM" if dt.hour < 12 else "PM"
    choices = [
        f"{dt.year}-{dt.month:02d}-{dt.day:02d} {dt.hour:02d}:{dt.minute:02d}",
        f"{dt.day:02d}.{dt.month:02d}.{dt.year} {dt.hour:02d}:{dt.minute:02d}",
        f"{dt.month:02d}/{dt.day:02d}/{dt.year} {dt.hour:02d}:{dt.minute:02d}",
        f"{MONTH_ABBR[dt.month - 1]} {dt.day} {dt.year} {hour12}:{dt.minute:02d}{ampm}",
    ]
    return rng.choice(choices)


def impossible_a(dt: datetime, rng: random.Random) -> str:
    """Declared format, but not a real calendar date."""
    day, month, year = impossible_date_parts(dt.year, dt.month, dt.day, rng)
    return f"{day:02d}-{month:02d}-{year} {dt.hour:02d}:{dt.minute:02d}"


def bad_pincode(valid: str, rng: random.Random) -> str:
    """A malformed pincode."""
    kind = rng.choice(["five_digits", "space", "letter_o", "na"])
    if kind == "five_digits":
        return valid[:5]
    if kind == "space":
        return valid[:3] + " " + valid[3:]
    if kind == "letter_o":
        pos = valid.find("0")
        if pos < 0:
            pos = len(valid) - 1  # no zero to replace: replace the last digit instead
        return valid[:pos] + "O" + valid[pos + 1 :]
    return "NA"


# ---------- building Source A ----------


def _fiscal_year(dt: datetime) -> str:
    start = dt.year if dt.month >= 4 else dt.year - 1
    return f"{start}-{(start + 1) % 100:02d}"


def _invoice_numbers(rows) -> dict:
    """invoice_no per order_id: fiscal year plus a running 7-digit count within the year."""
    first_seen = {}
    for r in rows:
        first_seen[r["order_id"]] = r["purchase"]
    counters, result = {}, {}
    for order_id, purchase in sorted(first_seen.items(), key=lambda kv: (kv[1], kv[0])):
        fy = _fiscal_year(purchase)
        counters[fy] = counters.get(fy, 0) + 1
        result[order_id] = f"INV/{fy}/{counters[fy]:07d}"
    return result


def _pay_mode(seed, order_id) -> str:
    """Canonical payment mode for an order, drawn by the configured shares."""
    x = random.Random(f"{seed}|pay|{order_id}").random()
    total = 0.0
    for mode, share in settings.PAYMENT_SHARES.items():
        total += share
        if x < total:
            return mode
    return mode  # guards against rounding at the very top


def load_base_rows(con) -> list[dict]:
    """Order lines (items joined to orders) from bronze, sorted by order_id then line number."""
    sql = (
        "SELECT i.order_id, i.order_item_id, i.product_id, i.seller_id, i.price, i.freight_value, "
        "o.customer_id, o.order_status, o.order_purchase_timestamp, o.order_approved_at, "
        "o.order_delivered_carrier_date, o.order_delivered_customer_date "
        f"FROM {settings.ITEMS_TABLE} i JOIN {settings.ORDERS_TABLE} o ON i.order_id = o.order_id"
    )
    rows = []
    for r in con.execute(sql).fetchall():
        rows.append(
            {
                "order_id": r[0],
                "item": int(r[1]),
                "product_id": r[2],
                "seller_id": r[3],
                "price": r[4],
                "freight": r[5],
                "customer_id": r[6],
                "status": r[7],
                "purchase": parse_ts(r[8]),
                "approved": parse_ts(r[9]),
                "carrier": parse_ts(r[10]),
                "delivered": parse_ts(r[11]),
            }
        )
    rows.sort(key=lambda r: (r["order_id"], r["item"]))
    return rows


def _build_one(r, invoices, codes, seed):
    """Turn one bronze line into (export dict, truth dict) before any fault."""
    key = f"{r['order_id']}|{r['item']}"
    stamps = [t for t in (r["purchase"], r["approved"], r["carrier"], r["delivered"]) if t]
    last_updated = max(stamps).replace(second=0)
    code = random.Random(f"{seed}|code|{key}").choice(codes[r["seller_id"]])
    status_text = random.Random(f"{seed}|status|{key}").choice(STATUS_VARIANTS[r["status"]])
    pay = _pay_mode(seed, r["order_id"])
    pay_text = random.Random(f"{seed}|paytext|{key}").choice(PAYMENT_VARIANTS[pay])
    pin = pincode_for(seed, r["customer_id"])
    price, freight = to_inr(r["price"]), to_inr(r["freight"])
    money_rng = random.Random(f"{seed}|money|{key}")
    out = {
        "invoice_no": invoices[r["order_id"]],
        "order_ref": r["order_id"],
        "line_no": str(r["item"]),
        "product_ref": r["product_id"],
        "seller_code": code,
        "order_date": fmt_a(r["purchase"]),
        "last_updated": fmt_a(last_updated),
        "status_text": status_text,
        "payment_mode": pay_text,
        "customer_pincode": pin,
        "unit_price_inr": format_amount(price, money_rng),
        "freight_inr": format_amount(freight, money_rng),
    }
    truth = {
        "record_uid": key,
        "true_order_id": r["order_id"],
        "true_line_no": str(r["item"]),
        "true_seller_id": r["seller_id"],
        "true_seller_code": code,
        "true_order_date": r["purchase"].strftime("%Y-%m-%d %H:%M"),
        "true_status": r["status"],
        "true_payment_mode": pay,
        "true_customer_pincode": pin,
        "true_unit_price_inr": f"{price:.2f}",
        "true_freight_inr": f"{freight:.2f}",
    }
    return out, truth, last_updated


def _apply_fault(code, out, r, seed):
    """Damage one cell of the export row according to the fault code."""
    key = f"{r['order_id']}|{r['item']}"
    rng = random.Random(f"{seed}|fault|A|{code}|{key}")
    if code == "DATE_FORMAT":
        out["order_date"] = wrong_format_a(r["purchase"], rng)
    elif code == "DATE_IMPOSSIBLE":
        out["order_date"] = impossible_a(r["purchase"], rng)
    elif code == "ORDER_REF_BLANK":
        out["order_ref"] = ""
    elif code == "STATUS_JUNK":
        out["status_text"] = rng.choice(STATUS_JUNK_VALUES)
    elif code == "AMOUNT_JUNK":
        out["unit_price_inr"] = rng.choice(AMOUNT_JUNK_VALUES)
    elif code == "PINCODE_BAD":
        out["customer_pincode"] = bad_pincode(out["customer_pincode"], rng)


def _stale_copy(out, r, last_updated, seed):
    """An older version of a clean row, or None if the row is not eligible."""
    key = f"{r['order_id']}|{r['item']}"
    rng = random.Random(f"{seed}|stale_status|A|{key}")
    old = dict(out)
    carrier = r["carrier"].replace(second=0) if r["carrier"] else None
    approved = r["approved"].replace(second=0) if r["approved"] else None
    if r["status"] == "delivered" and carrier and carrier < last_updated:
        old["status_text"] = rng.choice(STATUS_VARIANTS["shipped"])
        old["last_updated"] = fmt_a(carrier)
        return old
    if (
        r["status"] in ("shipped", "processing", "invoiced")
        and approved
        and approved < last_updated
    ):
        old["status_text"] = rng.choice(STATUS_VARIANTS["approved"])
        old["last_updated"] = fmt_a(approved)
        return old
    return None


def build_order_lines(base_rows, codes, seed: int = settings.SEED):
    """Build Source A export rows and key rows. Returns (export_rows, key_rows, info)."""
    n = len(base_rows)
    invoices = _invoice_numbers(base_rows)
    built = [_build_one(r, invoices, codes, seed) for r in base_rows]

    faults = pick_fault_rows(random.Random(f"{seed}|faults|A"), n, settings.FAULT_RATES_A)
    for i, code in faults.items():
        _apply_fault(code, built[i][0], base_rows[i], seed)

    # Duplicates are copied only from fault-free rows.
    dup_rng = random.Random(f"{seed}|dups|A")
    clean = [i for i in range(n) if i not in faults]
    n_exact = round(settings.DUP_RATES_A["exact"] * n)
    n_stale = round(settings.DUP_RATES_A["stale"] * n)
    exact_idx = dup_rng.sample(clean, n_exact)
    used = set(exact_idx)
    stale_pool, stale_versions = [], {}
    for i in clean:
        if i in used:
            continue
        old = _stale_copy(built[i][0], base_rows[i], built[i][2], seed)
        if old is not None:
            stale_pool.append(i)
            stale_versions[i] = old
    if len(stale_pool) < n_stale:
        raise RuntimeError(
            f"STOP: only {len(stale_pool)} rows can have a stale copy, need {n_stale}"
        )
    stale_idx = dup_rng.sample(stale_pool, n_stale)

    # (export dict, truth dict, version_rank, duplicate_kind, fault_code)
    items = [(built[i][0], built[i][1], 0, "none", faults.get(i, "")) for i in range(n)]
    for i in exact_idx:
        items.append((dict(built[i][0]), built[i][1], 0, "exact", ""))
    for i in stale_idx:
        items.append((stale_versions[i], built[i][1], 1, "stale", ""))
    random.Random(f"{seed}|rows|A").shuffle(items)

    export_rows, key_rows = [], []
    for number, (out, truth, rank, kind, fault) in enumerate(items, start=1):
        export_rows.append(out)
        key = {"source_row_number": number}
        key.update(truth)
        key.update({"version_rank": rank, "duplicate_kind": kind, "fault_code": fault})
        key_rows.append(key)
    return export_rows, key_rows, {"base_rows": n}
