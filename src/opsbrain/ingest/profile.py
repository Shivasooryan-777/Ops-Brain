"""Preliminary profile of the bronze tables. All numbers come from DuckDB queries."""

from opsbrain import config
from opsbrain.store.db import get_connection

ORDERS_TABLE = "olist_orders_dataset"
NEEDED_COLUMNS = [
    "order_status",
    "order_purchase_timestamp",
    "order_delivered_customer_date",
    "order_estimated_delivery_date",
]

HEADING = (
    "# PRELIMINARY PROFILE: informational only. "
    "This is NOT the official label code (that is built in Phase 2)."
)

# Shortcuts for the orders queries. TRY_CAST gives NULL for bad values instead of crashing.
PURCHASE = "TRY_CAST(order_purchase_timestamp AS TIMESTAMP)"
DELIVERED = "TRY_CAST(order_delivered_customer_date AS TIMESTAMP)"
PROMISED = "TRY_CAST(order_estimated_delivery_date AS TIMESTAMP)"


def _md_table(headers, rows) -> list[str]:
    """Render rows as a markdown table."""
    lines = ["| " + " | ".join(headers) + " |", "|" + "---|" * len(headers)]
    for r in rows:
        lines.append("| " + " | ".join(str(v) for v in r) + " |")
    return lines + [""]


def _tables(con) -> list[str]:
    rows = con.execute(
        "SELECT table_name FROM information_schema.tables "
        "WHERE table_schema='main' AND table_name NOT LIKE '\\_%' ESCAPE '\\' ORDER BY 1"
    ).fetchall()
    return [r[0] for r in rows]


def _columns(con, table) -> list[str]:
    rows = con.execute(
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_name=? ORDER BY ordinal_position",
        [table],
    ).fetchall()
    return [r[0] for r in rows]


def _table_section(con, table) -> list[str]:
    cols = _columns(con, table)
    rows = con.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]
    sums = ", ".join(
        f'SUM(CASE WHEN "{c}" IS NULL OR TRIM("{c}") = \'\' THEN 1 ELSE 0 END)' for c in cols
    )
    nulls = con.execute(f'SELECT {sums} FROM "{table}"').fetchone()
    out = [f"### {table}", "", f"Rows: {rows}", ""]
    return out + _md_table(["column", "null or empty"], list(zip(cols, nulls)))


def _check_orders(con) -> None:
    """Stop (clear error) if the orders table or any needed column is missing."""
    if ORDERS_TABLE not in _tables(con):
        raise RuntimeError(f"Expected table {ORDERS_TABLE} (olist_orders_dataset.csv) is missing.")
    missing = [c for c in NEEDED_COLUMNS if c not in _columns(con, ORDERS_TABLE)]
    if missing:
        raise RuntimeError(f"Orders table is missing expected columns: {missing}")


def _one(con, sql):
    return con.execute(sql).fetchone()


def _orders_section(con) -> tuple[list[str], dict]:
    t = f'"{ORDERS_TABLE}"'
    facts = {}
    out = ["## Orders profile", ""]

    status = con.execute(
        f"SELECT order_status, COUNT(*) FROM {t} GROUP BY 1 ORDER BY 2 DESC"
    ).fetchall()
    out += ["### Orders by status", ""] + _md_table(["order_status", "orders"], status)

    total = _one(con, f"SELECT COUNT(*) FROM {t}")[0]
    first, last = _one(con, f"SELECT MIN({PURCHASE}), MAX({PURCHASE}) FROM {t}")
    delivered_n = _one(con, f"SELECT COUNT({DELIVERED}) FROM {t}")[0]
    promised_n = _one(con, f"SELECT COUNT({PROMISED}) FROM {t}")[0]
    bad = _one(
        con,
        f"SELECT "
        f"SUM(CASE WHEN TRIM(order_purchase_timestamp)<>'' AND {PURCHASE} IS NULL THEN 1 ELSE 0 END),"
        f"SUM(CASE WHEN TRIM(order_delivered_customer_date)<>'' AND {DELIVERED} IS NULL "
        f"THEN 1 ELSE 0 END),"
        f"SUM(CASE WHEN TRIM(order_estimated_delivery_date)<>'' AND {PROMISED} IS NULL "
        f"THEN 1 ELSE 0 END) FROM {t}",
    )
    out += ["### Dates", ""]
    out += _md_table(
        ["measure", "value"],
        [
            ["total orders", total],
            ["earliest purchase", first],
            ["latest purchase", last],
            ["orders with a delivered date", delivered_n],
            ["orders with a promised date", promised_n],
            ["unparseable purchase values", bad[0]],
            ["unparseable delivered values", bad[1]],
            ["unparseable promised values", bad[2]],
        ],
    )
    facts.update(total=total, first=first, last=last)

    # Late rule (business_rules 6.1): delivered DATE strictly after promised DATE.
    late, ontime = _one(
        con,
        f"SELECT SUM(CASE WHEN CAST({DELIVERED} AS DATE) > CAST({PROMISED} AS DATE) THEN 1 ELSE 0 END),"
        f"SUM(CASE WHEN CAST({DELIVERED} AS DATE) <= CAST({PROMISED} AS DATE) THEN 1 ELSE 0 END) "
        f"FROM {t} WHERE {DELIVERED} IS NOT NULL AND {PROMISED} IS NOT NULL",
    )
    pct = round(100.0 * late / (late + ontime), 2)
    q = _one(
        con,
        f"SELECT quantile_cont(d, 0.25), quantile_cont(d, 0.5), quantile_cont(d, 0.75) FROM ("
        f"SELECT date_diff('day', CAST({DELIVERED} AS DATE), CAST({PROMISED} AS DATE)) AS d "
        f"FROM {t} WHERE {DELIVERED} IS NOT NULL AND {PROMISED} IS NOT NULL)",
    )
    impossible = _one(con, f"SELECT COUNT(*) FROM {t} WHERE {DELIVERED} < {PURCHASE}")[0]
    out += ["### Late orders (rule 6.1, among delivered orders with a promised date)", ""]
    out += _md_table(
        ["measure", "value"],
        [
            ["late (delivered date after promised date)", late],
            ["not late", ontime],
            ["percent late", pct],
            ["days early, 25th percentile (positive = early, negative = late)", q[0]],
            ["days early, median", q[1]],
            ["days early, 75th percentile", q[2]],
            ["impossible records (delivered earlier than purchase)", impossible],
        ],
    )
    facts.update(pct=pct, median=q[1], impossible=impossible)

    monthly = con.execute(
        f"SELECT strftime({PURCHASE}, '%Y-%m') AS month, COUNT(*) FROM {t} GROUP BY 1 ORDER BY 1"
    ).fetchall()
    out += ["### Orders per month (by purchase date)", ""]
    out += _md_table(["month", "orders"], monthly)

    nov = con.execute(
        f"SELECT CAST({PURCHASE} AS DATE) AS day, COUNT(*) FROM {t} "
        f"WHERE {PURCHASE} >= TIMESTAMP '2017-11-01' AND {PURCHASE} < TIMESTAMP '2017-12-01' "
        f"GROUP BY 1 ORDER BY 1"
    ).fetchall()
    top5 = con.execute(
        f"SELECT CAST({PURCHASE} AS DATE) AS day, COUNT(*) FROM {t} "
        f"WHERE {PURCHASE} IS NOT NULL GROUP BY 1 ORDER BY 2 DESC, 1 LIMIT 5"
    ).fetchall()
    out += ["### Daily orders in November 2017", ""] + _md_table(["day", "orders"], nov)
    out += ["### Five busiest days overall", ""] + _md_table(["day", "orders"], top5)
    facts.update(nov={str(d): n for d, n in nov}, top5=top5)
    return out, facts


def _verify_section(facts) -> list[str]:
    bf = facts["nov"].get("2017-11-24")
    top = facts["top5"][0]
    rows = [
        [
            "Olist size and dates (~100k orders, 2016 to 2018)",
            f"Computed: {facts['total']} orders; purchases from {facts['first']} to {facts['last']}.",
        ],
        [
            "Promised date may be generous; how early do typical orders arrive",
            f"Computed: median {facts['median']} days early; {facts['pct']} percent late.",
        ],
        [
            "Black Friday 2017 appears in the data (2017-11-24)",
            f"Computed: {bf} orders on 2017-11-24; busiest day overall is {top[0]} with {top[1]}.",
        ],
        ["Olist licence is non-commercial", "cannot be verified from the data; owner must check"],
        [
            "Indian datasets lack delivery timestamps",
            "cannot be verified from the data; owner must check",
        ],
    ]
    out = ["## Items marked [VERIFY] in the master document", ""]
    return out + _md_table(["item", "finding"], rows)


def build_report() -> str:
    """Build the whole report text from the bronze database."""
    con = get_connection(config.BRONZE_DB, read_only=True)
    try:
        _check_orders(con)
        lines = [HEADING, "", "## Tables", ""]
        for table in _tables(con):
            lines += _table_section(con, table)
        orders_lines, facts = _orders_section(con)
        lines += orders_lines + _verify_section(facts)
    finally:
        con.close()
    return "\n".join(lines) + "\n"


def write_report() -> str:
    """Write reports/data_profile.md and return its path."""
    config.REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    path = config.REPORTS_DIR / "data_profile.md"
    path.write_text(build_report(), encoding="utf-8")
    return str(path)
