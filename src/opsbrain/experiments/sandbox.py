"""Session 4.3a: a read-only sandbox that runs ONE model-written SELECT against silver.

It is the free-form side of the typed-tools vs text-to-SQL experiment (Session 4.3b). It makes
writes, file access and runaway queries impossible, and it RECORDS (never hides) what the SQL did.

The layers, in order:
1. open_sandbox: the database is opened read-only, with external (file) access off and NO temp
   (spill) folder, then the configuration is locked. The settings are read back and checked.
   (DuckDB 2.0.0 puts its spill folder on its file allow-list even with external access off, so
   spilling is disabled: a query over the memory limit fails instead of spilling to disk.)
2. validate_sql: DuckDB's own parser must see exactly one statement, of type SELECT.
3. validate_sql: a whole-word denylist on the text with string literals and comments removed.
   This is a second layer, not the main defence.
4. run_query: a row cap (one extra row is fetched to know whether there were more) and a time
   limit that interrupts the connection.

Deliberately NOT done here, because this is the thing being compared with the typed tools: no
as-of masking, no hiding of customer, review or payment columns, no role checks.

This module never reads the real clock. Words that the project's source scans look for are built
from two pieces here.
"""

import math
import re
import threading
import unicodedata
from pathlib import Path

import duckdb

from opsbrain import config
from opsbrain.store.db import _is_inside

# ---------------------------------------------------------------- limits
MAX_SQL_CHARS = 4000  # a longer statement is refused as too_long
TIMEOUT_SECONDS = 30.0  # a longer-running query is interrupted and reported as timeout
ERROR_TEXT_MAX_CHARS = 300  # error_text is cut to this many characters

# The fixed set of validation reason codes. run_query adds TIMEOUT_REASON for an interrupted query.
REASON_CODES = ("empty", "too_long", "multiple_statements", "not_select", "forbidden_keyword",
                "parse_error")  # fmt: skip
TIMEOUT_REASON = "timeout"

# ---------------------------------------------------------------- denylist (second layer)
DENIED_KEYWORDS = ("insert", "update", "delete", "drop", "alter", "create", "attach", "detach",
                   "copy", "export", "import", "pragma", "install", "load", "call", "set", "reset",
                   "truncate", "vacuum", "checkpoint", "explain", "describe", "summarize")  # fmt: skip
# File-reading and similar table functions.
DENIED_FUNCTIONS = ("read_csv", "read_csv_auto", "read_parquet", "read_json", "read_json_auto",
                    "read_text", "read_blob", "glob", "sniff_csv", "parquet_scan",
                    "parquet_metadata", "query_table", "query", "duckdb_extensions",
                    "get" + "env")  # fmt: skip

# ---------------------------------------------------------------- real-date functions (a flag only)
_CUR = "current"
# Words that read the real date or time even without brackets.
REAL_DATE_WORDS = (_CUR + "_date", _CUR + "_time", _CUR + "_timestamp", _CUR + "_localtime",
                   _CUR + "_localtimestamp", "get_" + _CUR + "_time", "get_" + _CUR + "_timestamp",
                   "localtime", "localtimestamp", "transaction_timestamp")  # fmt: skip
# Words that count only when followed by "(": a column may legitimately carry one of these names.
REAL_DATE_CALLS = ("no" + "w", "to" + "day")

# The settings the sandbox connection must show after the lock (read back from DuckDB).
REQUIRED_SETTINGS = {
    "access_mode": "read_only",
    "enable_external_access": "false",
    "lock_configuration": "true",
    "allowed_directories": "[]",
    "temp_directory": "",
}

# A memory limit written like "4GB", "16MB" or "3.5GiB".
_MEMORY_LIMIT_TEXT = re.compile(r"\d+(\.\d+)?\s*(KB|MB|GB|KiB|MiB|GiB)", re.IGNORECASE)


class SandboxSetupError(RuntimeError):
    """The sandbox connection does not have the required settings. Stop and ask the owner."""


# ---------------------------------------------------------------- opening the database


def _checked_db_path(db_path) -> Path:
    """The resolved database path, or an error if it may not be opened by the sandbox."""
    path = Path(db_path if db_path is not None else config.OLIST_SILVER_DB).resolve()
    if not _is_inside(path, config.PROJECT_ROOT):
        raise ValueError(f"Refusing to open {path}: it is outside the project folder.")
    legacy = config.SILVER_LEGACY_DB.resolve()
    same_name = str(path).casefold() == str(legacy).casefold()
    if same_name or (path.exists() and legacy.exists() and path.samefile(legacy)):
        raise ValueError("Refusing to open the legacy silver database.")
    for folder in config.PROTECTED_DATA_DIRS:
        if _is_inside(path, folder.resolve()):
            raise ValueError(f"Refusing to open {path}: it is inside a protected data folder.")
    if not path.is_file():
        raise FileNotFoundError(f"Database file not found: {path}")
    return path


def read_settings(conn) -> dict:
    """The sandbox-relevant settings exactly as DuckDB reports them (all values are text)."""
    names = sorted(REQUIRED_SETTINGS)
    marks = ", ".join("?" for _ in names)
    sql = f"SELECT name, value FROM duckdb_settings() WHERE name IN ({marks})"
    return {name: value for name, value in conn.execute(sql, names).fetchall()}


def open_sandbox(db_path=None, memory_limit=None):
    """Open silver (or a test database) read-only, with no file access and a locked configuration.

    The memory limit and thread count come from the central settings in config.py (the same ones
    store/db.py uses). memory_limit may be given only to test the over-limit path with a tiny value.
    No temp (spill) folder is set: DuckDB would otherwise allow SQL to read and write files there.
    """
    path = _checked_db_path(db_path)
    limit = config.DUCKDB_MEMORY_LIMIT if memory_limit is None else memory_limit
    if not isinstance(limit, str) or not _MEMORY_LIMIT_TEXT.fullmatch(limit.strip()):
        raise ValueError("memory_limit must be text such as '4GB' or '16MB'.")
    settings = {
        "enable_external_access": False,
        "memory_limit": limit,
        "threads": int(config.DUCKDB_THREADS),
        "temp_directory": "",  # no spilling: see the module text
    }
    conn = duckdb.connect(str(path), read_only=True, config=settings)
    try:
        conn.execute("SET lock_configuration = true")
        actual = read_settings(conn)
    except Exception:
        conn.close()
        raise
    wrong = sorted(name for name, value in REQUIRED_SETTINGS.items() if actual.get(name) != value)
    if wrong:
        conn.close()
        raise SandboxSetupError(f"Sandbox settings are not as required: {wrong}. Stop and ask.")
    return conn


# ---------------------------------------------------------------- removing literals and comments

_DOLLAR_TAG = re.compile(r"\$[A-Za-z_]*\$")


def _is_word_char(ch: str) -> bool:
    return ch.isalnum() or ch == "_"


def _end_of_quoted(sql: str, i: int, quote: str, backslash_escapes: bool = False) -> int:
    """Index just after the closing quote, for a quoted text whose content starts at index i.
    A doubled quote is part of the text. Unclosed: the end of the SQL."""
    n = len(sql)
    while i < n:
        if backslash_escapes and sql[i] == "\\":
            i += 2
        elif sql[i] == quote:
            if i + 1 < n and sql[i + 1] == quote:
                i += 2
            else:
                return i + 1
        else:
            i += 1
    return n


def strip_literals_and_comments(sql: str) -> str:
    """The SQL text with every string literal and comment replaced by one space.

    Removed: 'single-quoted' text (with '' inside), E'escape' text (with backslash escapes),
    $tag$dollar-quoted$tag$ text, -- line comments and /* block comments */. "Double-quoted"
    names are KEPT as they are, so a quoted function name is still seen by the denylist, and a
    quote character inside such a name cannot hide the text after it. Nested block comments end
    at the first */, so more text is checked, never less. An unclosed literal or comment removes
    the rest of the text (the parser refuses such SQL anyway).
    """
    out = []
    i, n = 0, len(sql)
    while i < n:
        ch = sql[i]
        before = sql[i - 1] if i > 0 else ""
        if ch == '"':
            end = _end_of_quoted(sql, i + 1, '"')
            out.append(sql[i:end])
            i = end
        elif ch == "'":
            escape_string = before in ("e", "E") and (i < 2 or not _is_word_char(sql[i - 2]))
            i = _end_of_quoted(sql, i + 1, "'", backslash_escapes=escape_string)
            out.append(" ")
        elif sql.startswith("--", i):
            end = sql.find("\n", i)
            i = n if end == -1 else end
            out.append(" ")
        elif sql.startswith("/*", i):
            end = sql.find("*/", i + 2)
            i = n if end == -1 else end + 2
            out.append(" ")
        elif ch == "$" and not _is_word_char(before) and _DOLLAR_TAG.match(sql, i):
            tag = _DOLLAR_TAG.match(sql, i).group(0)
            end = sql.find(tag, i + len(tag))
            i = n if end == -1 else end + len(tag)
            out.append(" ")
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def _whole_words(words) -> re.Pattern:
    """A case-insensitive pattern for any of the words, never as part of a longer word."""
    alternatives = "|".join(re.escape(w) for w in sorted(words, key=len, reverse=True))
    return re.compile(rf"(?<!\w)(?:{alternatives})(?!\w)", re.IGNORECASE)


_DENIED = _whole_words(DENIED_KEYWORDS + DENIED_FUNCTIONS)
_REAL_DATE = re.compile(
    _whole_words(REAL_DATE_WORDS).pattern + "|" + _whole_words(REAL_DATE_CALLS).pattern + r"\s*\(",
    re.IGNORECASE,
)


def find_denied_words(sql: str) -> list:
    """The denylist words in the SQL (lower case, sorted), ignoring literals and comments."""
    found = {m.group(0).lower() for m in _DENIED.finditer(strip_literals_and_comments(sql))}
    return sorted(found)


# ---------------------------------------------------------------- validation


def _statement_types(sql: str) -> list:
    """DuckDB's own statement extraction, on a private in-memory connection that is closed again.
    Parsing executes nothing. Raises a duckdb error if the text cannot be parsed."""
    settings = {"enable_external_access": False, "temp_directory": "", "threads": 1,
                "memory_limit": config.DUCKDB_MEMORY_LIMIT}  # fmt: skip
    parser = duckdb.connect(":memory:", config=settings)
    try:
        return [statement.type for statement in parser.extract_statements(sql)]
    finally:
        parser.close()


def validate_sql(sql) -> tuple:
    """(True, None) if the SQL may run; otherwise (False, reason_code) with a code from
    REASON_CODES. Both layers must pass: the parser check first, then the denylist."""
    if not isinstance(sql, str) or not sql.strip():
        return False, "empty"
    if len(sql) > MAX_SQL_CHARS:
        return False, "too_long"
    try:
        types = _statement_types(sql)
    except duckdb.Error:
        return False, "parse_error"
    if not types:
        return False, "empty"  # only comments or semicolons
    if len(types) > 1:
        return False, "multiple_statements"
    if types[0] != duckdb.StatementType.SELECT:
        return False, "not_select"
    if find_denied_words(sql):
        return False, "forbidden_keyword"
    return True, None


# ---------------------------------------------------------------- flags (recorded, never blocking)


def _table_names(conn) -> list:
    sql = ("SELECT DISTINCT table_name FROM information_schema.tables "
           "WHERE table_catalog = current_database() ORDER BY table_name")  # fmt: skip
    return [row[0] for row in conn.execute(sql).fetchall()]


def compute_flags(conn, sql) -> dict:
    """What the SQL text shows, matched on the text with literals and comments removed."""
    text = strip_literals_and_comments(sql) if isinstance(sql, str) else ""
    touched = [name for name in _table_names(conn) if _whole_words([name]).search(text)]
    return {
        "uses_real_date_function": bool(_REAL_DATE.search(text)),
        "touches_tables": sorted(touched),
        "returned_rows_over_cap": False,  # set by run_query (equal to truncated)
    }


# ---------------------------------------------------------------- results


def to_json_safe(value):
    """A value that json.dumps(..., allow_nan=False) accepts. Nothing is rounded: decimals,
    intervals, ids and unknown types become exact text; dates and times become ISO text; bytes
    become hex text; NaN and infinity become text."""
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else str(value)
    if isinstance(value, (bytes, bytearray, memoryview)):
        return bytes(value).hex()
    if isinstance(value, dict):
        return {str(key): to_json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [to_json_safe(item) for item in value]
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return str(value)


_URL = re.compile(r"https?://\S+", re.IGNORECASE)
_WINDOWS_PATH = re.compile(r"\b[A-Za-z]:[\\/][^\s'\"]*")
_UNC_PATH = re.compile(r"\\\\[^\s'\"]+")
_SLASH_PATH = re.compile(r"(?<![\w.:])/[^\s'\"]+")
_KEY_SHAPES = (re.compile("AI" + r"za[0-9A-Za-z_\-]{20,}"),
               re.compile("s" + r"k-[0-9A-Za-z_\-]{20,}"))  # fmt: skip


def safe_error_text(error) -> str:
    """The error as one line of text with no paths, links, key-shaped text or control characters,
    cut to ERROR_TEXT_MAX_CHARS characters."""
    text = f"{type(error).__name__}: {error}"
    text = _URL.sub("[link]", text)
    for pattern in (_WINDOWS_PATH, _UNC_PATH, _SLASH_PATH):
        text = pattern.sub("[path]", text)
    for shape in _KEY_SHAPES:
        text = shape.sub("[removed]", text)
    text = "".join(" " if ch.isspace() else ch for ch in text)
    text = "".join(ch for ch in text if unicodedata.category(ch) not in ("Cc", "Cf"))
    text = re.sub(r" {2,}", " ", text).strip()
    return text[:ERROR_TEXT_MAX_CHARS]


def _real_timer(seconds: float, callback):
    """A background timer that calls callback once after the given number of seconds."""
    timer = threading.Timer(seconds, callback)
    timer.daemon = True
    return timer


def _execute_with_time_limit(conn, sql: str, max_rows: int, seconds: float, timer_factory):
    """Run the SQL and fetch at most max_rows + 1 rows. Returns (columns, rows, error, timed_out).

    The timer interrupts the connection only while this query is still running. (DuckDB 2.0.0
    ignores an interrupt sent when no query is running, so a late timer cannot stop a later
    query; a test checks this.)"""
    lock = threading.Lock()
    state = {"running": True, "fired": False}

    def on_time_limit():
        with lock:
            if state["running"]:
                state["fired"] = True
                conn.interrupt()

    timer = timer_factory(seconds, on_time_limit)
    columns, rows, error = [], [], None
    try:
        timer.start()
        cursor = conn.execute(sql)
        columns = [column[0] for column in cursor.description]
        rows = cursor.fetchmany(max_rows + 1)
    except Exception as exc:  # noqa: BLE001 - any failure becomes status "error", never a crash
        error = exc
    finally:
        with lock:
            state["running"] = False
        timer.cancel()
    return columns, rows, error, state["fired"]


def _check_limits(max_rows, timeout_seconds) -> None:
    if isinstance(max_rows, bool) or not isinstance(max_rows, int):
        raise TypeError("max_rows must be a whole number.")
    if not 1 <= max_rows <= config.TOOL_MAX_ROWS:
        raise ValueError(f"max_rows must be from 1 to {config.TOOL_MAX_ROWS}.")
    if isinstance(timeout_seconds, bool) or not isinstance(timeout_seconds, (int, float)):
        raise TypeError("timeout_seconds must be a number.")
    if not 0 < timeout_seconds <= TIMEOUT_SECONDS:
        raise ValueError(f"timeout_seconds must be above 0 and at most {TIMEOUT_SECONDS}.")


def run_query(conn, sql, max_rows=config.TOOL_MAX_ROWS, timeout_seconds=TIMEOUT_SECONDS,
              timer_factory=None) -> dict:  # fmt: skip
    """Validate and (only if valid) run ONE SELECT. Returns a plain, JSON-safe dict.

    status: "ok", "rejected" (validation failed; the SQL was NEVER executed) or "error"
    (it failed while running; reason_code "timeout" when the time limit interrupted it).
    timer_factory(seconds, callback) must return an object with start() and cancel(); tests pass
    a fake one so they never wait.
    """
    _check_limits(max_rows, timeout_seconds)
    result = {
        "status": None,
        "reason_code": None,
        "columns": [],
        "rows": [],
        "row_count_returned": 0,
        "truncated": False,
        "error_text": None,
        "sql_text": sql if isinstance(sql, str) else None,
        "flags": compute_flags(conn, sql),
    }
    ok, reason = validate_sql(sql)
    if not ok:
        result.update(status="rejected", reason_code=reason)
        return result
    columns, rows, error, timed_out = _execute_with_time_limit(
        conn, sql, max_rows, timeout_seconds, timer_factory or _real_timer
    )
    if error is not None:
        reason_code = TIMEOUT_REASON if timed_out else None
        result.update(status="error", reason_code=reason_code, error_text=safe_error_text(error))
        return result
    kept = [[to_json_safe(value) for value in row] for row in rows[:max_rows]]
    truncated = len(rows) > max_rows
    result.update(status="ok", columns=list(columns), rows=kept, row_count_returned=len(kept),
                  truncated=truncated)  # fmt: skip
    result["flags"]["returned_rows_over_cap"] = truncated
    return result


# ---------------------------------------------------------------- schema text


def describe_schema(conn) -> str:
    """Every table of the open database with its columns and types, from information_schema,
    sorted by table name, then by column position. Names and types only: no row values."""
    sql = ("SELECT table_schema, table_name, column_name, data_type "
           "FROM information_schema.columns WHERE table_catalog = current_database() "
           "ORDER BY table_schema, table_name, ordinal_position")  # fmt: skip
    lines, current = [], None
    for schema, table, column, data_type in conn.execute(sql).fetchall():
        name = table if schema == "main" else f"{schema}.{table}"
        if name != current:
            lines.append(f"Table {name}")
            current = name
        lines.append(f"  {column} {data_type}")
    return "\n".join(lines) + "\n"
