"""The audit log: an append-only, hash-chained table in the app SQLite database.

Each entry stores who did what, when (pretend time), with which inputs, and the result.
Each entry also stores the fingerprint (SHA-256 hash) of the entry before it, so changing or
removing any past entry breaks the chain, and verify_chain finds the first broken entry.

Three database triggers block UPDATE and DELETE and force new rows to be appended in order.
Honest limit: someone with write access to the file can drop the triggers and recompute the
whole chain. Only a head written down OUTSIDE the database (an "anchor") detects that.
"""

import hashlib
import json
from datetime import date, datetime
from decimal import Decimal
from enum import Enum

from pydantic import BaseModel, ConfigDict

# The prev_hash of the very first entry: 64 zero characters.
GENESIS = "0" * 64

# The allowed outcomes of an entry.
OUTCOMES = ("allowed", "denied", "error", "info")

# The three trigger names (fixed). verify_chain checks that all three exist.
TRIGGER_NAMES = ("audit_no_update", "audit_no_delete", "audit_insert_in_order")

# Dict keys containing any of these words (any upper/lower case) have their value hidden.
SECRET_KEY_WORDS = ("api_key", "apikey", "secret", "token", "password", "authorization", "bearer")
REDACTED = "[REDACTED]"

# Inputs or results longer than this (in characters) are replaced by a small marker.
MAX_JSON_CHARS = 4000

# The columns of audit_log, in table order.
COLUMNS = (
    "seq", "at", "actor_user_id", "actor_role", "event_type", "subject",
    "inputs_json", "outcome", "result_json", "prev_hash", "entry_hash",
)  # fmt: skip

_OUTCOME_LIST = ", ".join(f"'{o}'" for o in OUTCOMES)

# The schema. f-strings here only use the fixed code constants above, never user input.
# No column has a default value, so the database never fills in a time by itself.
SCHEMA_STATEMENTS = (
    f"""CREATE TABLE IF NOT EXISTS audit_log (
        seq INTEGER PRIMARY KEY,
        at TEXT NOT NULL,
        actor_user_id TEXT NOT NULL,
        actor_role TEXT NOT NULL,
        event_type TEXT NOT NULL,
        subject TEXT NOT NULL,
        inputs_json TEXT NOT NULL,
        outcome TEXT NOT NULL CHECK (outcome IN ({_OUTCOME_LIST})),
        result_json TEXT NOT NULL,
        prev_hash TEXT NOT NULL,
        entry_hash TEXT NOT NULL UNIQUE
    )""",
    """CREATE TRIGGER IF NOT EXISTS audit_no_update BEFORE UPDATE ON audit_log
    BEGIN
        SELECT RAISE(ABORT, 'audit_log is append-only: UPDATE is not allowed');
    END""",
    """CREATE TRIGGER IF NOT EXISTS audit_no_delete BEFORE DELETE ON audit_log
    BEGIN
        SELECT RAISE(ABORT, 'audit_log is append-only: DELETE is not allowed');
    END""",
    f"""CREATE TRIGGER IF NOT EXISTS audit_insert_in_order BEFORE INSERT ON audit_log
    BEGIN
        SELECT RAISE(ABORT, 'audit_log: a new entry must have the next seq and the newest hash')
        WHERE NEW.seq IS NOT (SELECT COALESCE(MAX(seq), 0) + 1 FROM audit_log)
           OR NEW.prev_hash IS NOT COALESCE(
                (SELECT entry_hash FROM audit_log ORDER BY seq DESC LIMIT 1), '{GENESIS}');
    END""",
)


# ---------------------------------------------------------------- errors


class AuditError(Exception):
    """Base class of the audit log errors."""


class AuditTransactionError(AuditError):
    """append_entry or append_entry_in_transaction was called in the wrong transaction state."""


class ClockError(AuditError):
    """The clock's time cannot be used for the audit log (for example it has a timezone)."""


# ---------------------------------------------------------------- turning values into text


def _is_secret_key(key: str) -> bool:
    """True if the dict key looks like it holds a secret (case-insensitive)."""
    lowered = key.lower()
    return any(word in lowered for word in SECRET_KEY_WORDS)


def _to_plain(value):
    """Turn a value into plain JSON types, hiding secrets. Unsupported types raise TypeError."""
    if value is None or isinstance(value, (bool, int, float, str)):
        return value  # JSON-native (a str Enum such as Role is also a str: stored as its text)
    if isinstance(value, Enum):
        return _to_plain(value.value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (list, tuple)):
        return [_to_plain(item) for item in value]
    if isinstance(value, dict):
        plain = {}
        for key, item in value.items():
            if not isinstance(key, str):
                raise TypeError(f"Audit dict keys must be text, got {type(key).__name__}")
            plain[key] = REDACTED if _is_secret_key(key) else _to_plain(item)
        return plain
    raise TypeError(f"Cannot store a value of type {type(value).__name__} in the audit log")


def canonical_json(value) -> str:
    """The one fixed way to write a value as JSON text (sorted keys, no spaces, ASCII only)."""
    plain = _to_plain(value)
    return json.dumps(
        plain, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False
    )


def _capped_json(value) -> str:
    """Canonical JSON, or a small marker (length + sha256) if the text is too long."""
    text = canonical_json(value)
    if len(text) <= MAX_JSON_CHARS:
        return text
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    return canonical_json({"length": len(text), "sha256": digest, "truncated": True})


def compute_entry_hash(
    seq, at, actor_user_id, actor_role, event_type, subject, inputs_json, outcome, result_json,
    prev_hash,
) -> str:  # fmt: skip
    """SHA-256 of the entry's stored text. Verification uses the stored text, never re-serializes."""
    fields = [seq, at, actor_user_id, actor_role, event_type, subject, inputs_json, outcome,
              result_json, prev_hash]  # fmt: skip
    text = json.dumps(fields, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def clock_text(clock) -> str:
    """The pretend clock's current instant as ISO text with seconds, e.g. 2017-11-27T00:00:00."""
    instant = clock.now()
    if not isinstance(instant, datetime) or instant.tzinfo is not None:
        raise ClockError("The audit log needs a plain datetime with no timezone from the clock.")
    return instant.isoformat(timespec="seconds")


# ---------------------------------------------------------------- writing entries


def append_entry_in_transaction(
    conn, clock, actor_user_id, actor_role, event_type, subject, inputs, outcome, result
) -> int:
    """Add one entry inside a transaction that the CALLER opened. Never commits.

    Used when another write and its log entry must succeed or fail together.
    Returns the new entry's seq.
    """
    if not conn.in_transaction:
        raise AuditTransactionError("append_entry_in_transaction needs an open transaction.")
    if outcome not in OUTCOMES:
        raise ValueError(f"Unknown audit outcome: {outcome!r}")
    at = clock_text(clock)
    inputs_json = _capped_json(inputs)
    result_json = _capped_json(result)

    # Read the newest entry to find the next seq and the hash to link to.
    newest = conn.execute(
        "SELECT seq, entry_hash FROM audit_log ORDER BY seq DESC LIMIT 1"
    ).fetchone()
    seq, prev_hash = (1, GENESIS) if newest is None else (newest[0] + 1, newest[1])

    entry_hash = compute_entry_hash(
        seq, at, actor_user_id, actor_role, event_type, subject, inputs_json, outcome,
        result_json, prev_hash,
    )  # fmt: skip
    conn.execute(
        "INSERT INTO audit_log (seq, at, actor_user_id, actor_role, event_type, subject, "
        "inputs_json, outcome, result_json, prev_hash, entry_hash) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (seq, at, actor_user_id, actor_role, event_type, subject, inputs_json, outcome,
         result_json, prev_hash, entry_hash),
    )  # fmt: skip
    return seq


def append_entry(
    conn, clock, actor_user_id, actor_role, event_type, subject, inputs, outcome, result
) -> int:
    """Add one entry in its own transaction (BEGIN IMMEDIATE ... COMMIT). Returns the new seq.

    Raises if a transaction is already open. On any error the transaction is rolled back and
    the error is raised again (nothing is swallowed).
    """
    if conn.in_transaction:
        raise AuditTransactionError("append_entry opens its own transaction; one is already open.")
    conn.execute("BEGIN IMMEDIATE")
    try:
        seq = append_entry_in_transaction(
            conn, clock, actor_user_id, actor_role, event_type, subject, inputs, outcome, result
        )
        conn.execute("COMMIT")
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    return seq


# ---------------------------------------------------------------- reading entries


def list_entries(conn, after_seq: int = 0, limit: int = 100) -> list:
    """Entries with seq greater than after_seq, as plain dicts, ordered by seq."""
    rows = conn.execute(
        f"SELECT {', '.join(COLUMNS)} FROM audit_log WHERE seq > ? ORDER BY seq LIMIT ?",
        (after_seq, limit),
    ).fetchall()
    return [dict(zip(COLUMNS, row)) for row in rows]


def get_chain_head(conn) -> tuple:
    """(seq, entry_hash) of the newest entry, or (0, GENESIS) if the log is empty.

    The owner can write this down outside the database as an "anchor" for verify_chain.
    """
    newest = conn.execute(
        "SELECT seq, entry_hash FROM audit_log ORDER BY seq DESC LIMIT 1"
    ).fetchone()
    return (0, GENESIS) if newest is None else (newest[0], newest[1])


# ---------------------------------------------------------------- verification


class VerifyResult(BaseModel):
    """The result of verify_chain. entries_checked = entries that passed before any problem."""

    model_config = ConfigDict(frozen=True)

    ok: bool
    entries_checked: int
    first_bad_seq: int | None
    reason: str
    triggers_ok: bool
    head_seq: int
    head_hash: str


def _table_exists(conn) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'audit_log'"
    ).fetchone()
    return row is not None


def _collapse_spaces(text: str) -> str:
    """Replace every run of spaces, tabs and line breaks by one space."""
    return " ".join(text.split())


def _expected_trigger_texts() -> dict:
    """The text SQLite stores for each audit trigger (it drops "IF NOT EXISTS"), spaces collapsed."""
    expected = {}
    for statement in SCHEMA_STATEMENTS[1:]:  # the three triggers come after the table
        stored_form = statement.replace("CREATE TRIGGER IF NOT EXISTS", "CREATE TRIGGER", 1)
        name = stored_form.split()[2]
        expected[name] = _collapse_spaces(stored_form)
    return expected


def _trigger_problem(conn) -> str:
    """'' if the three triggers exist with the expected text; otherwise a plain reason."""
    rows = conn.execute("SELECT name, sql FROM sqlite_master WHERE type = 'trigger'").fetchall()
    found = {name: sql for name, sql in rows}
    for name, expected_text in _expected_trigger_texts().items():
        if name not in found:
            return "one or more of the three protecting triggers is missing."
        if _collapse_spaces(found[name] or "") != expected_text:
            return f"the trigger {name} exists but its text was changed (it may not protect)."
    return ""


def _first_chain_problem(rows) -> tuple:
    """Walk the entries in seq order. Returns (entries_ok, bad_seq, reason); bad_seq None = fine."""
    expected_seq, expected_prev = 1, GENESIS
    for count, row in enumerate(rows):
        entry = dict(zip(COLUMNS, row))
        seq = entry["seq"]
        if seq != expected_seq:
            return count, seq, f"seq {seq} found where seq {expected_seq} was expected (a gap)."
        if entry["prev_hash"] != expected_prev:
            return count, seq, f"entry {seq} does not link to the entry before it (prev_hash)."
        fields = [entry[name] for name in COLUMNS[:-1]]  # every column except entry_hash
        if compute_entry_hash(*fields) != entry["entry_hash"]:
            return count, seq, f"entry {seq} was changed: its stored hash does not match."
        expected_seq, expected_prev = seq + 1, entry["entry_hash"]
    return len(rows), None, ""


def verify_chain(conn, expected_head=None) -> VerifyResult:
    """Check the whole chain in ONE read transaction and stop at the FIRST problem.

    Order: table exists, seq has no gap, prev_hash links, stored hashes, the three triggers
    (present AND with the expected text, so a same-name trigger that does nothing is found),
    and (if given) the head equals expected_head = (seq, entry_hash) written down earlier.
    """
    if conn.in_transaction:
        raise AuditTransactionError("verify_chain opens its own read transaction.")
    conn.execute("BEGIN")
    try:
        trigger_problem = _trigger_problem(conn)
        triggers_ok = trigger_problem == ""
        if not _table_exists(conn):
            return VerifyResult(
                ok=False, entries_checked=0, first_bad_seq=None,
                reason="the audit_log table is missing.", triggers_ok=triggers_ok,
                head_seq=0, head_hash=GENESIS,
            )  # fmt: skip
        rows = conn.execute(f"SELECT {', '.join(COLUMNS)} FROM audit_log ORDER BY seq").fetchall()
        head_seq, head_hash = get_chain_head(conn)
    finally:
        conn.execute("COMMIT")

    checked, bad_seq, reason = _first_chain_problem(rows)
    if bad_seq is None and not triggers_ok:
        reason = trigger_problem
    elif bad_seq is None and expected_head is not None:
        expected_seq, expected_hash = expected_head
        if (head_seq, head_hash) != (expected_seq, expected_hash):
            reason = (
                f"the current head (seq {head_seq}) does not match the anchor (seq "
                f"{expected_seq} and its hash): entries were removed or the chain was rewritten."
            )
    ok = bad_seq is None and reason == ""
    return VerifyResult(
        ok=ok, entries_checked=checked, first_bad_seq=bad_seq,
        reason=reason or "the chain is intact.", triggers_ok=triggers_ok,
        head_seq=head_seq, head_hash=head_hash,
    )  # fmt: skip
