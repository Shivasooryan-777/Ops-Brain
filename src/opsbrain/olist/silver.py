"""Build the Olist silver layer from the all-text bronze tables.

Design principle: NO SILENT DROPS. Every bronze row ends up in exactly one place:
the silver table or the quarantine table (with ONE reason). Nothing is guessed or fixed.
Everything is written in ONE transaction, so a failed check leaves no half-built silver file.
"""

from pathlib import Path

from opsbrain import config
from opsbrain.clean.pipeline import check_output_path
from opsbrain.olist import contracts, labels, summary
from opsbrain.olist.tables import REASON_CODES, SPECS, TableSpec, silver_columns
from opsbrain.store.db import attach_read_only, get_connection

# Whitespace characters that count as "empty": space, tab, line feed, carriage return.
WHITESPACE = "' ' || chr(9) || chr(10) || chr(13)"

TS_FORMAT = "%Y-%m-%d %H:%M:%S"
TS_REGEX = r"[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2}"
INT_REGEX = r"[+-]?[0-9]+"
DEC_REGEX = r"[+-]?[0-9]+(\.[0-9]{1,2})?"  # at most 2 decimals: no silent rounding
DOUBLE_REGEX = r"[+-]?([0-9]+(\.[0-9]*)?|\.[0-9]+)"
ZIP_REGEX = r"[0-9]{5}"

# The checks to run for each referential link: (name, child table, child column, parent, column)
REFERENTIAL_LINKS = [
    ("order_items -> orders", "order_items", "order_id", "orders", "order_id"),
    ("order_items -> products", "order_items", "product_id", "products", "product_id"),
    ("order_items -> sellers", "order_items", "seller_id", "sellers", "seller_id"),
    ("orders -> customers", "orders", "customer_id", "customers", "customer_id"),
    ("order_payments -> orders", "order_payments", "order_id", "orders", "order_id"),
    ("order_reviews -> orders", "order_reviews", "order_id", "orders", "order_id"),
]


class AccountingError(Exception):
    """bronze_rows != silver_rows + quarantine_rows for some table."""


class OrphanError(Exception):
    """Some child rows point to a parent that is not in silver."""


# ---------------------------------------------------------------- SQL pieces


def _clean_expr(name: str) -> str:
    """SQL text: the raw value with outer whitespace removed; NULL when empty."""
    return f"NULLIF(TRIM(\"_raw_{name}\", {WHITESPACE}), '')"


def _typed_expr(kind: str, name: str) -> str:
    """SQL text: the typed value of a column. NULL when it is missing OR does not parse."""
    m = f'"_clean_{name}"'
    if kind == "text":
        return f'CASE WHEN {m} IS NULL THEN NULL ELSE "_raw_{name}" END'
    if kind == "zip":
        return f"CASE WHEN regexp_full_match({m}, '{ZIP_REGEX}') THEN {m} END"
    if kind == "ts":
        return (
            f"CASE WHEN regexp_full_match({m}, '{TS_REGEX}') "
            f"THEN try_strptime({m}, '{TS_FORMAT}') END"
        )
    if kind == "int":
        return f"CASE WHEN regexp_full_match({m}, '{INT_REGEX}') THEN TRY_CAST({m} AS INTEGER) END"
    if kind == "dec":
        return (
            f"CASE WHEN regexp_full_match({m}, '{DEC_REGEX}') "
            f"THEN TRY_CAST({m} AS DECIMAL(12,2)) END"
        )
    if kind == "double":
        return (
            f"CASE WHEN regexp_full_match({m}, '{DOUBLE_REGEX}') THEN TRY_CAST({m} AS DOUBLE) END"
        )
    raise ValueError(f"Unknown column kind: {kind}")


def _does_not_parse(name: str) -> str:
    """SQL condition: the column has a value but it could not be parsed."""
    return f'("_clean_{name}" IS NOT NULL AND "{name}" IS NULL)'


def _check_list(spec: TableSpec) -> list:
    """All row checks in the fixed order: (SQL condition, reason code, detail)."""
    checks = []
    for c in spec.cols:  # 1. required columns
        if c.required:
            checks.append((f'"_clean_{c.name}" IS NULL', "MISSING_REQUIRED", c.name))
    for kind, code in (("ts", "BAD_TIMESTAMP"), ("int", "BAD_NUMBER"), ("dec", "BAD_NUMBER")):
        checks += [(_does_not_parse(c.name), code, c.name) for c in spec.cols if c.kind == kind]
    checks += [
        (_does_not_parse(c.name), "BAD_NUMBER", c.name) for c in spec.cols if c.kind == "double"
    ]
    checks += [(_does_not_parse(c.name), "BAD_ZIP", c.name) for c in spec.cols if c.kind == "zip"]
    return checks + list(spec.rules)  # last: the table-specific value rules


def _case(checks: list, part: int) -> str:
    """A CASE expression giving the reason code (part 1) or detail (part 2) of the first failure."""
    whens = " ".join(f"WHEN {check[0]} THEN '{check[part]}'" for check in checks)
    return f"CASE {whens} END" if whens else "NULL"


# ---------------------------------------------------------------- one table


def _stage_typed(con, spec: TableSpec) -> None:
    """Temp table _typed: the raw text, the cleaned text and the typed value of every column."""
    raw = ", ".join(f'b."{c.source}" AS "_raw_{c.name}"' for c in spec.cols)
    con.execute(
        f'CREATE OR REPLACE TEMP TABLE _raw AS SELECT b.rowid AS _rid, {raw} FROM bronze."{spec.bronze}" b'
    )
    clean = ", ".join(f'{_clean_expr(c.name)} AS "_clean_{c.name}"' for c in spec.cols)
    con.execute(f"CREATE OR REPLACE TEMP TABLE _clean AS SELECT *, {clean} FROM _raw")
    typed = ", ".join(f'{_typed_expr(c.kind, c.name)} AS "{c.name}"' for c in spec.cols)
    con.execute(f"CREATE OR REPLACE TEMP TABLE _typed AS SELECT *, {typed} FROM _clean")


def _decide_reasons(con, spec: TableSpec) -> None:
    """Temp table _result(_rid, reason_code, reason_detail): ONE reason per bad row."""
    checks = _check_list(spec)
    con.execute(
        f"CREATE OR REPLACE TEMP TABLE _first AS SELECT _rid, "
        f"{_case(checks, 1)} AS reason_code, {_case(checks, 2)} AS reason_detail FROM _typed"
    )
    if not spec.key:  # no key: no duplicate checks
        con.execute("CREATE OR REPLACE TEMP TABLE _result AS SELECT * FROM _first")
        return
    # Duplicate checks look only at rows that passed every earlier check.
    key = ", ".join(f't."{k}"' for k in spec.key)
    sig = ", ".join(f'c{i} := t."_raw_{c.name}"' for i, c in enumerate(spec.cols))
    con.execute(
        f"CREATE OR REPLACE TEMP TABLE _good AS SELECT t._rid, {key}, "
        f"CAST(to_json(struct_pack({sig})) AS VARCHAR) AS sig "
        f"FROM _typed t JOIN _first f USING (_rid) WHERE f.reason_code IS NULL"
    )
    group_cols = ", ".join(f'"{k}"' for k in spec.key)
    on = " AND ".join(f'g."{k}" = s."{k}"' for k in spec.key)
    con.execute(
        f"CREATE OR REPLACE TEMP TABLE _groups AS SELECT {group_cols}, COUNT(*) AS n, "
        f"COUNT(DISTINCT sig) AS n_sig, MIN(_rid) AS first_rid FROM _good GROUP BY {group_cols}"
    )
    con.execute(
        "CREATE OR REPLACE TEMP TABLE _dup AS SELECT g._rid, CASE "
        "WHEN s.n_sig > 1 THEN 'KEY_CONFLICT' "
        "WHEN g._rid <> s.first_rid THEN 'EXACT_DUPLICATE_ROW' END AS reason_code "
        f"FROM _good g JOIN _groups s ON {on} WHERE s.n > 1"
    )
    detail = "key: " + ", ".join(spec.key)
    con.execute(
        f"CREATE OR REPLACE TEMP TABLE _result AS SELECT f._rid, "
        f"COALESCE(f.reason_code, d.reason_code) AS reason_code, "
        f"CASE WHEN f.reason_code IS NOT NULL THEN f.reason_detail "
        f"WHEN d.reason_code IS NOT NULL THEN '{detail}' END AS reason_detail "
        f"FROM _first f LEFT JOIN _dup d USING (_rid)"
    )


def _write_silver_and_quarantine(con, spec: TableSpec) -> None:
    """Create the silver table (good rows) and quarantine_<table> (bad rows, original text)."""
    ddl = ", ".join(f'"{name}" {sql_type}' for name, sql_type in silver_columns(spec))
    con.execute(f'CREATE OR REPLACE TABLE "{spec.name}" ({ddl})')
    own = ", ".join(f'v."{c.name}"' for c in spec.cols)
    extra = "".join(f", {expr}" for expr, _, _ in spec.derived)
    con.execute(
        f'INSERT INTO "{spec.name}" SELECT {own}{extra} FROM _typed v '
        f"JOIN _result r USING (_rid) {spec.join} WHERE r.reason_code IS NULL ORDER BY v._rid"
    )
    q_ddl = ", ".join(f'"{c.source}" VARCHAR' for c in spec.cols)
    con.execute(
        f'CREATE OR REPLACE TABLE "quarantine_{spec.name}" '
        f"({q_ddl}, reason_code VARCHAR, reason_detail VARCHAR, bronze_rowid BIGINT)"
    )
    originals = ", ".join(f'v."_raw_{c.name}"' for c in spec.cols)
    con.execute(
        f'INSERT INTO "quarantine_{spec.name}" SELECT {originals}, r.reason_code, '
        f"r.reason_detail, v._rid FROM _typed v JOIN _result r USING (_rid) "
        f"WHERE r.reason_code IS NOT NULL ORDER BY v._rid"
    )


def build_table(con, spec: TableSpec) -> dict:
    """Build one silver table and its quarantine table. Returns the accounting numbers."""
    _stage_typed(con, spec)
    _decide_reasons(con, spec)
    _write_silver_and_quarantine(con, spec)
    bronze_rows = con.execute(f'SELECT COUNT(*) FROM bronze."{spec.bronze}"').fetchone()[0]
    silver_rows = con.execute(f'SELECT COUNT(*) FROM "{spec.name}"').fetchone()[0]
    reasons = dict(
        con.execute(
            f'SELECT reason_code, COUNT(*) FROM "quarantine_{spec.name}" GROUP BY reason_code'
        ).fetchall()
    )
    return {
        "table": spec.name,
        "bronze_rows": bronze_rows,
        "silver_rows": silver_rows,
        "quarantine_rows": sum(reasons.values()),
        "reasons": {code: reasons.get(code, 0) for code in REASON_CODES},
    }


# ---------------------------------------------------------------- accounting and references


def check_accounting(rows: list) -> None:
    """Raise AccountingError unless bronze = silver + quarantine (and reasons add up) everywhere."""
    for r in rows:
        total = r["silver_rows"] + r["quarantine_rows"]
        if r["bronze_rows"] != total:
            raise AccountingError(
                f"Row accounting failed for {r['table']}: bronze {r['bronze_rows']} "
                f"!= silver {r['silver_rows']} + quarantine {r['quarantine_rows']}"
            )
        if sum(r["reasons"].values()) != r["quarantine_rows"]:
            raise AccountingError(f"Reason counts do not add up for {r['table']}")


def write_accounting_table(con, rows: list) -> None:
    """Store the accounting numbers in the table _row_accounting."""
    reason_cols = ", ".join(f"n_{code} BIGINT" for code in REASON_CODES)
    con.execute(
        "CREATE OR REPLACE TABLE _row_accounting (table_name VARCHAR, bronze_rows BIGINT, "
        f"silver_rows BIGINT, quarantine_rows BIGINT, {reason_cols})"
    )
    for r in rows:
        values = [r["table"], r["bronze_rows"], r["silver_rows"], r["quarantine_rows"]]
        values += [r["reasons"][code] for code in REASON_CODES]
        marks = ", ".join("?" for _ in values)
        con.execute(f"INSERT INTO _row_accounting VALUES ({marks})", values)


def write_referential_checks(con) -> list:
    """Count orphans for every link and store them in _referential_checks."""
    con.execute(
        "CREATE OR REPLACE TABLE _referential_checks (check_name VARCHAR, orphan_rows BIGINT, "
        "orphan_distinct_keys BIGINT)"
    )
    results = []
    for name, child, child_col, parent, parent_col in REFERENTIAL_LINKS:
        sql = (
            f'SELECT COUNT(*), COUNT(DISTINCT c."{child_col}") FROM "{child}" c WHERE NOT EXISTS '
            f'(SELECT 1 FROM "{parent}" p WHERE p."{parent_col}" = c."{child_col}")'
        )
        rows, keys = con.execute(sql).fetchone()
        con.execute("INSERT INTO _referential_checks VALUES (?, ?, ?)", [name, rows, keys])
        results.append((name, rows))
    return results


# ---------------------------------------------------------------- the whole build


def build_olist_silver(bronze_db=None, silver_db=None, summary_path=None) -> dict:
    """Build every silver table, the labels and the checks; write the summary report.

    Raises AccountingError or ContractError (and commits nothing) if a guard fails.
    If the only problem is orphans, the report is written FIRST, then OrphanError is raised.
    """
    bronze_db = Path(bronze_db or config.BRONZE_DB)
    silver_db = check_output_path(silver_db or config.OLIST_SILVER_DB)
    summary_path = Path(summary_path or config.REPORTS_DIR / "olist_silver_summary.md")

    con = get_connection(silver_db)
    try:
        attach_read_only(con, bronze_db, "bronze")
        con.execute("BEGIN TRANSACTION")
        try:
            accounting = [build_table(con, spec) for spec in SPECS]
            check_accounting(accounting)
            write_accounting_table(con, accounting)
            contracts.validate_silver(con)  # the second guard
            labels.build_label_tables(con)
            contracts.validate_labels(con)
            orphans = write_referential_checks(con)
            con.execute("COMMIT")
        except Exception:
            con.execute("ROLLBACK")
            raise
        text = summary.build_summary(con)
    finally:
        con.close()

    summary_path.parent.mkdir(parents=True, exist_ok=True)
    summary_path.write_text(text, encoding="utf-8")

    failed = [f"{name}: {rows} orphan rows" for name, rows in orphans if rows > 0]
    if failed:
        raise OrphanError("Referential checks failed: " + "; ".join(failed))
    return {"accounting": accounting, "orphans": orphans}
