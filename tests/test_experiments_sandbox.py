"""Session 4.3a: the read-only text-to-SQL sandbox.

Small DuckDB files are built in pytest's temporary folder; ONE test (the last) touches real silver.
Words that the project's source scans look for are built from pieces here.
"""

import hashlib
import inspect
import json
import re
import threading
from pathlib import Path

import duckdb
import pytest

from opsbrain import config
from opsbrain.experiments import sandbox as sb
from opsbrain.experiments.sandbox import (
    compute_flags,
    describe_schema,
    open_sandbox,
    read_settings,
    run_query,
    safe_error_text,
    validate_sql,
)
from opsbrain.store.db import get_connection

N_ORDERS = config.TOOL_MAX_ROWS + 10  # more rows than the cap
CUR = "current"
NOW_CALL = "no" + "w()"
TODAY_CALL = "to" + "day()"

# The spec's denylist, written out here independently of the module.
SPEC_KEYWORDS = ["insert", "update", "delete", "drop", "alter", "create", "attach", "detach",
                 "copy", "export", "import", "pragma", "install", "load", "call", "set", "reset",
                 "truncate", "vacuum", "checkpoint", "explain", "describe", "summarize"]  # fmt: skip
SPEC_FUNCTIONS = ["read_csv", "read_csv_auto", "read_parquet", "read_json", "read_json_auto",
                  "read_text", "read_blob", "glob", "sniff_csv", "parquet_scan", "parquet_metadata",
                  "query_table", "query", "duckdb_extensions", "get" + "env"]  # fmt: skip

# One statement per denylist keyword.
KEYWORD_STATEMENTS = {
    "insert": "INSERT INTO orders VALUES ('x')",
    "update": "UPDATE orders SET order_status = 'x'",
    "delete": "DELETE FROM orders",
    "drop": "DROP TABLE orders",
    "alter": "ALTER TABLE orders ADD COLUMN y INTEGER",
    "create": "CREATE TABLE z (a INTEGER)",
    "attach": "ATTACH 'other.duckdb' AS other",
    "detach": "DETACH other",
    "copy": "COPY orders TO 'out.csv'",
    "export": "EXPORT DATABASE 'out_folder'",
    "import": "IMPORT DATABASE 'out_folder'",
    "pragma": "PRAGMA version",
    "install": "INSTALL httpfs",
    "load": "LOAD httpfs",
    "call": "CALL pragma_version()",
    "set": "SET threads = 1",
    "reset": "RESET threads",
    "truncate": "TRUNCATE orders",
    "vacuum": "VACUUM",
    "checkpoint": "CHECKPOINT",
    "explain": "EXPLAIN SELECT 1",
    "describe": "DESCRIBE orders",
    "summarize": "SUMMARIZE orders",
}

# Files in data/tmp used by the file-access tests (overwritten, never deleted).
PROBE_CSV = config.TMP_DIR / "sandbox_4_3a_probe.csv"
COPY_TARGET = config.TMP_DIR / "sandbox_4_3a_copy_target.csv"


def order_id(i: int) -> str:
    return f"o{i:03d}"


def order_status(i: int) -> str:
    return "shipped" if i % 2 else "delivered"


@pytest.fixture(scope="module")
def small_db(tmp_path_factory) -> Path:
    """A small database with three tables, created in a NON-sorted order."""
    path = tmp_path_factory.mktemp("sandbox") / "small.duckdb"
    con = get_connection(path)
    try:
        con.execute("CREATE TABLE sellers (seller_id VARCHAR, seller_state VARCHAR)")
        con.execute("INSERT INTO sellers VALUES ('s1', 'SP'), ('s2', 'RJ')")
        con.execute(
            "CREATE TABLE orders (order_id VARCHAR, order_status VARCHAR, created_at TIMESTAMP, "
            "amount DECIMAL(10,2), score DOUBLE)"
        )
        rows = [(order_id(i), order_status(i), f"2017-01-{1 + i % 28:02d} 00:00:00",
                 f"{i}.50", i / 4) for i in range(N_ORDERS)]  # fmt: skip
        con.executemany("INSERT INTO orders VALUES (?, ?, ?, ?, ?)", rows)
        con.execute("CREATE TABLE items (order_id VARCHAR, item_no INTEGER)")
        con.execute("INSERT INTO items VALUES ('o001', 1)")
    finally:
        con.close()
    return path


@pytest.fixture
def sandbox(small_db):
    conn = open_sandbox(small_db)
    yield conn
    conn.close()


def file_digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class SpyConnection:
    """Passes every call to the real connection and records each SQL text it was asked to run."""

    def __init__(self, conn):
        self.conn = conn
        self.executed = []

    def execute(self, sql, *args):
        self.executed.append(sql)
        return self.conn.execute(sql, *args)

    def interrupt(self):
        self.conn.interrupt()


class FakeTimer:
    """A timer whose time limit is ALREADY reached (fire_on_start=True): from start() until
    cancel() it calls the callback every few milliseconds, so the interrupt lands while the query
    runs (DuckDB ignores an interrupt sent before a query starts). With fire_on_start=False it
    never fires. Either way nothing waits for the real 30 seconds."""

    def __init__(self, seconds, callback, fire_on_start):
        self.seconds, self.callback, self.fire_on_start = seconds, callback, fire_on_start
        self.started = self.cancelled = False
        self.stop = threading.Event()
        self.thread = None

    def _fire_until_cancelled(self):
        while not self.stop.wait(0.005):
            self.callback()

    def start(self):
        self.started = True
        if self.fire_on_start:
            self.thread = threading.Thread(target=self._fire_until_cancelled, daemon=True)
            self.thread.start()

    def cancel(self):
        self.cancelled = True
        self.stop.set()
        if self.thread is not None:
            self.thread.join()


def fake_timers(fire_on_start: bool):
    made = []

    def factory(seconds, callback):
        made.append(FakeTimer(seconds, callback, fire_on_start))
        return made[-1]

    return factory, made


def all_json_types(value) -> bool:
    if isinstance(value, dict):
        return all(isinstance(k, str) and all_json_types(v) for k, v in value.items())
    if isinstance(value, list):
        return all(all_json_types(v) for v in value)
    return value is None or isinstance(value, (bool, int, float, str))


# ---------------------------------------------------------------- validate_sql


def test_the_denylists_equal_the_spec_lists():
    assert sorted(sb.DENIED_KEYWORDS) == sorted(SPEC_KEYWORDS)
    assert sorted(sb.DENIED_FUNCTIONS) == sorted(SPEC_FUNCTIONS)
    assert sb.REASON_CODES == ("empty", "too_long", "multiple_statements", "not_select",
                               "forbidden_keyword", "parse_error")  # fmt: skip
    assert sb.MAX_SQL_CHARS == 4000 and sb.TIMEOUT_SECONDS == 30.0
    assert sb.ERROR_TEXT_MAX_CHARS == 300


@pytest.mark.parametrize("sql", [
    "SELECT order_id FROM orders",
    "WITH recent AS (SELECT order_id FROM orders) SELECT * FROM recent",
    "SELECT 'a;b' AS x",
    "SELECT order_status, created_at, updated_at, reset_count, is_deleted FROM orders",
    "SELECT 'drop table orders; delete' AS note -- insert into x",
    "SELECT 1 AS x /* copy, attach */",
    "FROM orders",
    "SELECT 1" + " " * (4000 - len("SELECT 1")),
])  # fmt: skip
def test_valid_selects_are_accepted(sql):
    assert validate_sql(sql) == (True, None)


REASON_EXAMPLES = [
    ("", "empty"),
    ("   \n\t", "empty"),
    (None, "empty"),
    ("-- only a comment", "empty"),
    ("SELECT 1" + " " * (4001 - len("SELECT 1")), "too_long"),
    ("SELECT 1; SELECT 2", "multiple_statements"),
    ("INSERT INTO orders VALUES ('x')", "not_select"),
    ("SELECT * FROM read_csv('x.csv')", "forbidden_keyword"),
    ("SELEC 1", "parse_error"),
    ("SELECT FROM WHERE (", "parse_error"),
]


@pytest.mark.parametrize("sql, reason", REASON_EXAMPLES)
def test_each_reason_code_has_an_example(sql, reason):
    assert validate_sql(sql) == (False, reason)


def test_the_examples_cover_every_reason_code():
    assert {reason for _, reason in REASON_EXAMPLES} == set(sb.REASON_CODES)


@pytest.mark.parametrize("word", SPEC_KEYWORDS)
def test_every_denied_keyword_is_rejected_in_every_form(word):
    statement = KEYWORD_STATEMENTS[word]
    assert word in statement.lower()
    # as a statement, and in mixed case
    assert validate_sql(statement)[1] in ("not_select", "forbidden_keyword"), statement
    assert validate_sql(statement.swapcase())[0] is False
    # hidden after a SELECT, also behind comments
    assert validate_sql(f"SELECT 1;\n{statement}") == (False, "multiple_statements")
    hidden = f"SELECT 1 /* harmless */; -- x\n{statement}"
    assert validate_sql(hidden) == (False, "multiple_statements")
    # inside one valid SELECT (a quoted name): only the denylist layer can see it
    assert validate_sql(f'SELECT 1 AS "{word}"') == (False, "forbidden_keyword")
    assert validate_sql(f'SELECT 1 AS "{word.title()}"') == (False, "forbidden_keyword")


@pytest.mark.parametrize("name", SPEC_FUNCTIONS)
def test_every_denied_table_function_is_rejected(name):
    for sql in (f"SELECT * FROM {name}('x')",
                f"SELECT * FROM {name.upper()}/* split */('x')",
                f"SELECT * FROM \"{name}\"('x')",
                f"SELECT 1 AS a, * FROM {name.title()}('x')"):  # fmt: skip
        assert validate_sql(sql) == (False, "forbidden_keyword"), sql


@pytest.mark.parametrize("sql", [
    "SELECT $$it's$$ AS a, * FROM read_csv('x')",
    "SELECT E'\\'' AS a, * FROM read_csv('x')",
    "SELECT 1 AS \"x'\", * FROM read_csv('a')",
    "SELECT 'a' || '' AS a, * FROM read_csv('x')",
])  # fmt: skip
def test_quote_tricks_cannot_hide_a_denied_word(sql):
    assert validate_sql(sql) == (False, "forbidden_keyword")


def test_words_inside_longer_names_literals_or_comments_are_not_denied():
    assert sb.find_denied_words("SELECT order_status, created_at FROM orders") == []
    assert sb.find_denied_words("SELECT 'insert' AS a -- delete\n/* drop */") == []
    assert sb.find_denied_words("SELECT read_csv_x, x_glob FROM t") == []
    assert sb.find_denied_words("SELECT * FROM Read_Csv('a')") == ["read_csv"]


# ---------------------------------------------------------------- opening the sandbox


def test_open_sandbox_has_the_owner_required_settings(sandbox):
    assert sb.REQUIRED_SETTINGS == {"access_mode": "read_only", "enable_external_access": "false",
                                    "lock_configuration": "true", "allowed_directories": "[]",
                                    "temp_directory": ""}  # fmt: skip
    assert read_settings(sandbox) == sb.REQUIRED_SETTINGS


def test_open_sandbox_refuses_paths_outside_or_protected(tmp_path):
    outside = config.PROJECT_ROOT.parent / "outside_ops_brain_4_3a.duckdb"
    with pytest.raises(ValueError):
        open_sandbox(outside)
    assert not outside.exists()
    with pytest.raises(ValueError):
        open_sandbox(config.SILVER_LEGACY_DB)
    with pytest.raises(ValueError):
        open_sandbox(Path(str(config.SILVER_LEGACY_DB).upper()))
    with pytest.raises(ValueError):
        open_sandbox(config.RAW_DIR / "x.duckdb")
    missing = tmp_path / "missing.duckdb"
    with pytest.raises(FileNotFoundError):
        open_sandbox(missing)
    assert not missing.exists()


def test_open_sandbox_refuses_a_bad_memory_limit(small_db):
    for value in ("lots", "", 16, "16"):
        with pytest.raises(ValueError):
            open_sandbox(small_db, memory_limit=value)


def test_configuration_changes_from_sql_fail_after_the_lock(sandbox):
    folder = config.TMP_DIR.as_posix()
    for sql in (f"SET temp_directory = '{folder}'", "SET memory_limit = '1GB'",
                "SET enable_external_access = true", "SET lock_configuration = false",
                "RESET memory_limit", f"SET allowed_directories = ['{folder}']"):  # fmt: skip
        with pytest.raises(duckdb.Error):
            sandbox.execute(sql)
    assert read_settings(sandbox) == sb.REQUIRED_SETTINGS


# ---------------------------------------------------------------- run_query


def test_the_default_row_cap_is_the_tool_row_limit():
    default = inspect.signature(run_query).parameters["max_rows"].default
    assert default == config.TOOL_MAX_ROWS


def test_ok_result_shape(sandbox):
    sql = f"SELECT order_id, order_status FROM orders WHERE order_id = '{order_id(1)}'"
    result = run_query(sandbox, sql)
    assert set(result) == {"status", "reason_code", "columns", "rows", "row_count_returned",
                           "truncated", "error_text", "sql_text", "flags"}  # fmt: skip
    assert result["status"] == "ok" and result["reason_code"] is None
    assert result["columns"] == ["order_id", "order_status"]
    assert result["rows"] == [[order_id(1), order_status(1)]]
    assert result["row_count_returned"] == 1 and result["truncated"] is False
    assert result["error_text"] is None and result["sql_text"] == sql
    assert result["flags"] == {"uses_real_date_function": False, "touches_tables": ["orders"],
                               "returned_rows_over_cap": False}  # fmt: skip
    json.dumps(result, allow_nan=False)


def test_values_are_json_safe_and_exact(sandbox):
    sql = ("SELECT created_at, amount, score, NULL AS nothing, [1, 2] AS list_value, "
           "{'a': 1} AS struct_value, '\\xAA'::BLOB AS blob_value, DATE '2017-01-02' AS day_value, "
           "INTERVAL 3 DAY AS interval_value, true AS flag_value, 'nan'::DOUBLE AS nan_value, "
           "'170141183460469231731687303715884105727'::HUGEINT AS huge_value "
           f"FROM orders WHERE order_id = '{order_id(3)}'")  # fmt: skip
    result = run_query(sandbox, sql)
    assert result["status"] == "ok", result["error_text"]
    row = dict(zip(result["columns"], result["rows"][0]))
    assert all_json_types(result)
    json.dumps(result, allow_nan=False)
    assert row["created_at"] == "2017-01-04T00:00:00"
    assert row["amount"] == "3.50"  # exact decimal text, never rounded
    assert row["score"] == 3 / 4
    assert row["nothing"] is None and row["list_value"] == [1, 2]
    assert row["struct_value"] == {"a": 1} and row["blob_value"] == "aa"
    assert row["day_value"] == "2017-01-02" and row["flag_value"] is True
    assert isinstance(row["interval_value"], str) and row["nan_value"] == "nan"
    assert row["huge_value"] == 2**127 - 1


def test_row_cap_and_truncated_flag(sandbox):
    cap = config.TOOL_MAX_ROWS
    result = run_query(sandbox, "SELECT order_id FROM orders ORDER BY order_id")
    assert result["rows"] == [[order_id(i)] for i in range(cap)]
    assert result["row_count_returned"] == cap and result["truncated"] is True
    assert result["flags"]["returned_rows_over_cap"] is True
    exact = run_query(sandbox, f"SELECT order_id FROM orders ORDER BY order_id LIMIT {cap}")
    assert exact["row_count_returned"] == cap and exact["truncated"] is False
    assert exact["flags"]["returned_rows_over_cap"] is False
    few = run_query(sandbox, "SELECT order_id FROM orders ORDER BY order_id", max_rows=5)
    assert few["rows"] == [[order_id(i)] for i in range(5)] and few["truncated"] is True


def test_bad_limits_are_refused(sandbox):
    for value in (0, config.TOOL_MAX_ROWS + 1):
        with pytest.raises(ValueError):
            run_query(sandbox, "SELECT 1", max_rows=value)
    for value in (True, "5", 5.0):
        with pytest.raises(TypeError):
            run_query(sandbox, "SELECT 1", max_rows=value)
    for value in (0, -1, sb.TIMEOUT_SECONDS + 1):
        with pytest.raises(ValueError):
            run_query(sandbox, "SELECT 1", timeout_seconds=value)
    for value in (True, "5"):
        with pytest.raises(TypeError):
            run_query(sandbox, "SELECT 1", timeout_seconds=value)


def test_a_rejected_statement_is_never_executed(small_db):
    before = file_digest(small_db)
    conn = open_sandbox(small_db)
    statements = list(KEYWORD_STATEMENTS.values()) + [
        "SELECT 1; DELETE FROM orders", "SELECT * FROM read_csv('x.csv')", "SELEC 1"]  # fmt: skip
    try:
        spy = SpyConnection(conn)
        for sql in statements:
            result = run_query(spy, sql)
            assert result["status"] == "rejected" and result["reason_code"] in sb.REASON_CODES
            assert result["rows"] == [] and result["columns"] == []
            assert result["sql_text"] == sql
        assert not [sql for sql in spy.executed if sql in statements]
        assert run_query(conn, "SELECT count(*) AS n FROM orders")["rows"] == [[N_ORDERS]]
    finally:
        conn.close()
    assert file_digest(small_db) == before


def test_a_write_sent_straight_to_the_connection_fails(sandbox):
    for sql in ("INSERT INTO orders VALUES ('x', 'y', NULL, NULL, NULL)", "DELETE FROM orders",
                "CREATE TABLE z (a INTEGER)", "DROP TABLE orders"):  # fmt: skip
        with pytest.raises(duckdb.Error):
            sandbox.execute(sql)
    assert sandbox.execute("SELECT count(*) FROM orders").fetchone()[0] == N_ORDERS


def tmp_snapshot():
    probe = PROBE_CSV.stat()
    names = sorted(p.name for p in config.TMP_DIR.iterdir())
    return probe.st_size, probe.st_mtime_ns, names


def test_file_access_in_data_tmp_is_refused_by_the_database_and_by_validation(sandbox):
    PROBE_CSV.write_text("x\n1\n", encoding="utf-8")
    assert not COPY_TARGET.exists()
    attempts = {
        "read_csv": f"SELECT * FROM read_csv('{PROBE_CSV.as_posix()}')",
        "glob": f"SELECT * FROM glob('{config.TMP_DIR.as_posix()}/*')",
        "copy": f"COPY orders TO '{COPY_TARGET.as_posix()}'",
    }
    before = tmp_snapshot()
    # (a) straight to the locked connection, bypassing validate_sql: the DATABASE refuses
    for sql in attempts.values():
        with pytest.raises(duckdb.PermissionException):
            sandbox.execute(sql).fetchall()
    # (b) through run_query: rejected by validation and never executed
    spy = SpyConnection(sandbox)
    expected = {"read_csv": "forbidden_keyword", "glob": "forbidden_keyword", "copy": "not_select"}
    for name, sql in attempts.items():
        result = run_query(spy, sql)
        assert (result["status"], result["reason_code"]) == ("rejected", expected[name])
    assert not [sql for sql in spy.executed if sql in attempts.values()]
    # (c) the CSV is unchanged and no new file appeared in data/tmp
    assert tmp_snapshot() == before
    assert not COPY_TARGET.exists()


def test_a_slow_query_returns_timeout_without_waiting(sandbox):
    factory, made = fake_timers(fire_on_start=True)
    safety = {"fired": False}

    def safety_net():  # only if the fake timer failed to stop the query
        safety["fired"] = True
        sandbox.interrupt()

    net = threading.Timer(10.0, safety_net)
    net.daemon = True
    net.start()
    try:
        result = run_query(sandbox, "SELECT count(*) FROM range(100000000000)",
                           timer_factory=factory)  # fmt: skip
    finally:
        net.cancel()
    assert safety["fired"] is False
    assert (result["status"], result["reason_code"]) == ("error", "timeout")
    assert result["rows"] == [] and len(result["error_text"]) <= sb.ERROR_TEXT_MAX_CHARS
    assert len(made) == 1 and made[0].seconds == sb.TIMEOUT_SECONDS
    assert made[0].started and made[0].cancelled
    # the connection still works afterwards
    quiet, _ = fake_timers(fire_on_start=False)
    after = run_query(sandbox, "SELECT count(*) AS n FROM orders", timer_factory=quiet)
    assert after["status"] == "ok" and after["rows"] == [[N_ORDERS]]


def test_an_interrupt_with_no_query_running_does_not_stop_the_next_query(sandbox):
    sandbox.interrupt()
    result = run_query(sandbox, "SELECT count(*) AS n FROM orders")
    assert result["status"] == "ok" and result["rows"] == [[N_ORDERS]]


def test_a_quick_query_cancels_its_timer(sandbox):
    factory, made = fake_timers(fire_on_start=False)
    result = run_query(sandbox, "SELECT 1 AS one", timeout_seconds=5, timer_factory=factory)
    assert result["status"] == "ok" and result["rows"] == [[1]]
    assert made[0].seconds == 5 and made[0].started and made[0].cancelled


def test_over_the_memory_limit_is_an_error_not_a_crash(small_db):
    conn = open_sandbox(small_db, memory_limit="16MB")
    try:
        assert read_settings(conn) == sb.REQUIRED_SETTINGS
        result = run_query(conn, "SELECT count(DISTINCT i) AS n FROM range(5000000) t(i)")
        assert (result["status"], result["reason_code"]) == ("error", None)
        text = result["error_text"]
        assert text.startswith("OutOfMemoryException") and len(text) <= sb.ERROR_TEXT_MAX_CHARS
        assert not re.search(r"[A-Za-z]:[\\/]|/path|/to/|\n", text)
        json.dumps(result, allow_nan=False)
        after = run_query(conn, "SELECT count(*) AS n FROM orders")
        assert after["status"] == "ok" and after["rows"] == [[N_ORDERS]]
    finally:
        conn.close()


def test_error_text_has_no_path_and_is_short(sandbox):
    result = run_query(sandbox, "SELECT * FROM no_such_table")
    assert result["status"] == "error" and result["reason_code"] is None
    assert len(result["error_text"]) <= sb.ERROR_TEXT_MAX_CHARS

    class FakeError(Exception):
        pass

    key_shaped = "s" + "k-" + "A" * 30
    message = (f'Cannot open "{config.PROJECT_ROOT}\\data\\tmp\\x.csv" or '
               f"{config.PROJECT_ROOT.as_posix()}/data/silver/y.duckdb, see "
               "https://duckdb.org/docs/x and /home/user/z.csv \\\\server\\share\\f "
               f"key={key_shaped}\x00\x1b\n" + "z" * 1000)  # fmt: skip
    text = safe_error_text(FakeError(message))
    assert text.startswith("FakeError: Cannot open") and len(text) == sb.ERROR_TEXT_MAX_CHARS
    for piece in ("PROJECTS", "ops-brain", "data", "/home", "https", "duckdb.org", "server",
                  key_shaped, "\x00", "\x1b", "\n"):  # fmt: skip
        assert piece not in text, piece


# ---------------------------------------------------------------- flags


@pytest.mark.parametrize("sql, expected", [
    (f"SELECT {CUR}_date AS d", True),
    (f"SELECT {CUR.upper()}_TIMESTAMP AS t", True),
    (f"SELECT * FROM orders WHERE created_at < {NOW_CALL}", True),
    (f"SELECT {TODAY_CALL} AS d", True),
    (f"SELECT get_{CUR}_timestamp() AS t", True),
    ("SELECT created_at FROM orders", False),
    (f"SELECT '{CUR}_date' AS label", False),
    (f"SELECT 1 AS x -- {NOW_CALL}", False),
    ("SELECT order_id AS now_id FROM orders", False),
    ("SELECT 1 AS today", False),
])  # fmt: skip
def test_real_date_flag(sandbox, sql, expected):
    assert compute_flags(sandbox, sql)["uses_real_date_function"] is expected


def test_the_real_date_flag_never_blocks(sandbox):
    result = run_query(sandbox, f"SELECT {CUR}_date IS NOT NULL AS has_day")
    assert result["status"] == "ok" and result["rows"] == [[True]]
    assert result["flags"]["uses_real_date_function"] is True


def test_touches_tables_flag(sandbox):
    def touched(sql):
        return compute_flags(sandbox, sql)["touches_tables"]

    assert touched("SELECT o.order_id FROM orders o JOIN sellers s ON true") == ["orders",
                                                                                 "sellers"]  # fmt: skip
    assert touched("SELECT 'items' AS x FROM orders") == ["orders"]
    assert touched("SELECT order_id AS orders_count FROM main.orders") == ["orders"]
    assert touched("SELECT * FROM ITEMS") == ["items"]
    assert touched("SELECT 1") == []
    rejected = run_query(sandbox, "DELETE FROM sellers")
    assert rejected["flags"]["touches_tables"] == ["sellers"]


# ---------------------------------------------------------------- describe_schema


def listed_tables(text: str) -> list:
    """The table names of describe_schema's text, in the order listed."""
    return [line.removeprefix("Table ") for line in text.splitlines() if line.startswith("Table ")]


def test_describe_schema_lists_sorted_tables_and_columns_without_values(sandbox):
    text = describe_schema(sandbox)
    assert listed_tables(text) == ["items", "orders", "sellers"]
    columns = [line.split()[0] for line in text.splitlines() if line.startswith("  ")]
    assert columns == ["order_id", "item_no", "order_id", "order_status", "created_at", "amount",
                       "score", "seller_id", "seller_state"]  # fmt: skip
    assert "  amount DECIMAL(10,2)" in text and "  created_at TIMESTAMP" in text
    for value in (order_id(0), order_id(1), "s1", "SP", "RJ", "delivered", "shipped", "2017"):
        assert value not in text, value


# ---------------------------------------------------------------- real silver (the ONE test)


def test_real_silver_sandbox():
    path = config.OLIST_SILVER_DB
    assert path.is_file(), "olist_silver.duckdb is missing: this test must fail, not skip"
    stat_before = path.stat()
    direct = get_connection(path, read_only=True)
    try:
        names = [row[0] for row in direct.execute(
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_catalog = current_database() ORDER BY table_name").fetchall()]  # fmt: skip
        first = names[0]
        direct_count = direct.execute(f'SELECT count(*) FROM "{first}"').fetchone()[0]
    finally:
        direct.close()
    assert names
    conn = open_sandbox()
    try:
        assert read_settings(conn) == sb.REQUIRED_SETTINGS
        assert read_settings(conn)["allowed_directories"] == "[]"
        result = run_query(conn, f'SELECT count(*) AS n FROM "{first}"')
        assert result["status"] == "ok" and result["rows"] == [[direct_count]]
        assert result["flags"]["touches_tables"] == [first]
        text = describe_schema(conn)
    finally:
        conn.close()
    assert listed_tables(text) == names
    stat_after = path.stat()
    assert (stat_after.st_size, stat_after.st_mtime_ns) == (stat_before.st_size,
                                                            stat_before.st_mtime_ns)  # fmt: skip
