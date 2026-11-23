"""The triggers block changes; with the triggers dropped (an attacker with file access),
verify_chain still finds every edit, and the anchor finds what the chain alone cannot."""

import hashlib
import json
import sqlite3
from datetime import datetime

import pytest

from opsbrain.clock import PretendClock
from opsbrain.store import audit
from opsbrain.store.app_db import create_schema, open_app_db

CLOCK = PretendClock(datetime(2017, 11, 27, 0, 0, 0))
N = 8  # entries in each test log
MIDDLE = 4


@pytest.fixture
def conn(tmp_path):
    connection = open_app_db(tmp_path / "app.sqlite")
    for i in range(N):
        audit.append_entry(connection, CLOCK, f"user_{i}", "admin", "test_event", f"s{i}",
                           {"i": i}, "info", {"done": i})  # fmt: skip
    yield connection
    connection.close()


def count_rows(conn):
    return conn.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0]


def drop_triggers(conn):
    """Simulate an attacker who can write the file: remove the protection."""
    for name in audit.TRIGGER_NAMES:
        conn.execute(f"DROP TRIGGER {name}")


def my_hash(row):
    """The test's own hash recomputation (independent of audit.py)."""
    fields = [row[c] for c in audit.COLUMNS[:-1]]
    text = json.dumps(fields, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def row_of(conn, seq):
    return next(r for r in audit.list_entries(conn) if r["seq"] == seq)


def insert_raw(conn, values, verb="INSERT"):
    columns = ", ".join(audit.COLUMNS)
    marks = ", ".join("?" for _ in audit.COLUMNS)
    conn.execute(f"{verb} INTO audit_log ({columns}) VALUES ({marks})", values)


def state(conn):
    return count_rows(conn), audit.verify_chain(conn)


# 10: the triggers


@pytest.mark.parametrize("column", audit.COLUMNS)
def test_update_of_any_column_is_blocked(conn, column):
    before = state(conn)
    value = 999 if column == "seq" else ("allowed" if column == "outcome" else "changed")
    with pytest.raises(sqlite3.DatabaseError):
        conn.execute(f"UPDATE audit_log SET {column} = ? WHERE seq = ?", (value, MIDDLE))
    assert state(conn) == before


def test_delete_is_blocked(conn):
    before = state(conn)
    with pytest.raises(sqlite3.DatabaseError):
        conn.execute("DELETE FROM audit_log WHERE seq = ?", (MIDDLE,))
    with pytest.raises(sqlite3.DatabaseError):
        conn.execute("DELETE FROM audit_log")
    assert state(conn) == before


def test_insert_or_replace_onto_existing_seq_is_blocked(conn):
    before = state(conn)
    old = row_of(conn, MIDDLE)
    fake = dict(old, inputs_json='{"i":"forged"}')
    fake["entry_hash"] = my_hash(fake)
    with pytest.raises(sqlite3.DatabaseError):
        insert_raw(conn, [fake[c] for c in audit.COLUMNS], verb="INSERT OR REPLACE")
    assert state(conn) == before


def test_insert_or_replace_through_the_unique_hash_is_blocked(conn):
    """A correct next seq and prev_hash, but a copied entry_hash: REPLACE would silently delete
    the old row. recursive_triggers makes the delete trigger fire, so it is blocked."""
    before = state(conn)
    head_seq, head_hash = audit.get_chain_head(conn)
    values = dict(row_of(conn, 1), seq=head_seq + 1, prev_hash=head_hash)
    with pytest.raises(sqlite3.DatabaseError):
        insert_raw(conn, [values[c] for c in audit.COLUMNS], verb="INSERT OR REPLACE")
    assert state(conn) == before


def _next_row(conn, seq, prev_hash):
    row = {"seq": seq, "at": "2017-11-27T00:00:00", "actor_user_id": "x", "actor_role": "admin",
           "event_type": "e", "subject": "s", "inputs_json": "{}", "outcome": "info",
           "result_json": "{}", "prev_hash": prev_hash}  # fmt: skip
    row["entry_hash"] = my_hash(row)
    return [row[c] for c in audit.COLUMNS]


def test_insert_with_wrong_seq_is_blocked(conn):
    before = state(conn)
    head_seq, head_hash = audit.get_chain_head(conn)
    for bad_seq in (head_seq + 2, head_seq, 0, -1):
        with pytest.raises(sqlite3.DatabaseError):
            insert_raw(conn, _next_row(conn, bad_seq, head_hash))
    assert state(conn) == before


def test_insert_with_wrong_prev_hash_is_blocked(conn):
    before = state(conn)
    head_seq, _ = audit.get_chain_head(conn)
    for bad_prev in ("f" * 64, audit.GENESIS, row_of(conn, 1)["entry_hash"]):
        with pytest.raises(sqlite3.DatabaseError):
            insert_raw(conn, _next_row(conn, head_seq + 1, bad_prev))
    assert state(conn) == before


def test_a_correct_raw_insert_passes_the_trigger(conn):
    """Positive control: the insert trigger is not simply blocking everything."""
    head_seq, head_hash = audit.get_chain_head(conn)
    insert_raw(conn, _next_row(conn, head_seq + 1, head_hash))
    assert count_rows(conn) == N + 1
    assert audit.verify_chain(conn).ok


# 11 to 18: tampering with the triggers dropped


def test_edit_middle_entry_is_found(conn):
    drop_triggers(conn)
    conn.execute("UPDATE audit_log SET inputs_json = ? WHERE seq = ?", ('{"i":"x"}', MIDDLE))
    result = audit.verify_chain(conn)
    assert not result.ok and result.first_bad_seq == MIDDLE


def test_delete_middle_entry_is_found_after_the_gap(conn):
    drop_triggers(conn)
    conn.execute("DELETE FROM audit_log WHERE seq = ?", (MIDDLE,))
    result = audit.verify_chain(conn)
    assert not result.ok and result.first_bad_seq == MIDDLE + 1


def test_swapping_two_seq_numbers_is_found(conn):
    drop_triggers(conn)
    a, b = 3, 6
    conn.execute("UPDATE audit_log SET seq = -1 WHERE seq = ?", (a,))
    conn.execute("UPDATE audit_log SET seq = ? WHERE seq = ?", (a, b))
    conn.execute("UPDATE audit_log SET seq = ? WHERE seq = -1", (b,))
    result = audit.verify_chain(conn)
    assert not result.ok and result.first_bad_seq == a


def test_edit_and_rehash_one_entry_fails_at_the_next(conn):
    drop_triggers(conn)
    row = dict(row_of(conn, MIDDLE), inputs_json='{"i":"forged"}')
    new_hash = my_hash(row)
    conn.execute("UPDATE audit_log SET inputs_json = ?, entry_hash = ? WHERE seq = ?",
                 (row["inputs_json"], new_hash, MIDDLE))  # fmt: skip
    result = audit.verify_chain(conn)
    assert not result.ok and result.first_bad_seq == MIDDLE + 1


def test_negative_control_unlinked_log_fails(tmp_path):
    """Every prev_hash is GENESIS (no link) and every hash is 'correct': must fail."""
    conn = open_app_db(tmp_path / "unlinked.sqlite")
    drop_triggers(conn)
    for seq in range(1, N + 1):
        insert_raw(conn, _next_row(conn, seq, audit.GENESIS))
    result = audit.verify_chain(conn)
    conn.close()
    assert not result.ok and result.first_bad_seq == 2


def test_rewriting_the_last_entry_needs_the_anchor(conn):
    anchor = audit.get_chain_head(conn)
    drop_triggers(conn)
    row = dict(row_of(conn, N), result_json='{"done":"forged"}')
    conn.execute("UPDATE audit_log SET result_json = ?, entry_hash = ? WHERE seq = ?",
                 (row["result_json"], my_hash(row), N))  # fmt: skip
    create_schema(conn)  # the attacker puts the triggers back afterwards
    assert audit.verify_chain(conn).ok  # the documented limit: invisible without an anchor
    anchored = audit.verify_chain(conn, expected_head=anchor)
    assert not anchored.ok


def test_deleting_the_last_entry_needs_the_anchor(conn):
    anchor = audit.get_chain_head(conn)
    drop_triggers(conn)
    conn.execute("DELETE FROM audit_log WHERE seq = ?", (N,))
    create_schema(conn)  # the attacker puts the triggers back afterwards
    assert audit.verify_chain(conn).ok  # tail truncation is invisible without an anchor
    anchored = audit.verify_chain(conn, expected_head=anchor)
    assert not anchored.ok
    assert anchored.head_seq == N - 1


def test_anchor_matching_the_head_is_ok(conn):
    assert audit.verify_chain(conn, expected_head=audit.get_chain_head(conn)).ok


@pytest.mark.parametrize("name", audit.TRIGGER_NAMES)
def test_a_missing_trigger_makes_the_result_not_ok(conn, name):
    conn.execute(f"DROP TRIGGER {name}")
    result = audit.verify_chain(conn)
    assert result.first_bad_seq is None  # every hash is still right
    assert not result.triggers_ok and not result.ok


def test_dropped_table_gives_not_ok_without_crash(conn):
    conn.execute("DROP TABLE audit_log")
    result = audit.verify_chain(conn)
    assert not result.ok and result.entries_checked == 0
    assert "missing" in result.reason
