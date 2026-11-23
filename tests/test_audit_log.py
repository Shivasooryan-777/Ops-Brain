"""Audit log basics: schema, chaining, hashing, time, redaction, size cap, unicode, transactions."""

import hashlib
import itertools
import json
from datetime import date, datetime
from decimal import Decimal

import pytest

from opsbrain.clock import PretendClock
from opsbrain.ontology.actions import Role
from opsbrain.store import audit, users
from opsbrain.store.app_db import create_schema, open_app_db

CLOCK = PretendClock(datetime(2017, 11, 27, 0, 0, 0))


@pytest.fixture
def conn(tmp_path):
    connection = open_app_db(tmp_path / "app.sqlite")
    yield connection
    connection.close()


def add(conn, n=1, clock=CLOCK, inputs=None, result=None, outcome="info"):
    """Append n simple entries and return their seqs."""
    return [
        audit.append_entry(conn, clock, "tester", "admin", "test_event", f"subject_{i}",
                           inputs if inputs is not None else {"i": i}, outcome,
                           result if result is not None else {"ok": True})
        for i in range(n)
    ]  # fmt: skip


def count_rows(conn):
    return conn.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0]


def my_hash(row):
    """The test's OWN recomputation of an entry hash (independent of audit.py)."""
    fields = [row["seq"], row["at"], row["actor_user_id"], row["actor_role"], row["event_type"],
              row["subject"], row["inputs_json"], row["outcome"], row["result_json"],
              row["prev_hash"]]  # fmt: skip
    text = json.dumps(fields, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def my_canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


# 1
def test_schema_and_triggers_exist_and_create_schema_is_idempotent(conn):
    def names(kind):
        rows = conn.execute("SELECT name FROM sqlite_master WHERE type = ?", (kind,)).fetchall()
        return {r[0] for r in rows}

    def audit_triggers():
        # Session 3.2 (owner-approved): only the triggers ON audit_log are compared, because the
        # workflow tables now add their own delete triggers to the same database.
        sql = "SELECT name FROM sqlite_master WHERE type = 'trigger' AND tbl_name = 'audit_log'"
        return {r[0] for r in conn.execute(sql).fetchall()}

    assert {"audit_log", "users"} <= names("table")
    assert audit_triggers() == {"audit_no_update", "audit_no_delete", "audit_insert_in_order"}
    add(conn, 3)
    create_schema(conn)
    create_schema(conn)
    assert audit_triggers() == {"audit_no_update", "audit_no_delete", "audit_insert_in_order"}
    assert count_rows(conn) == 3
    assert audit.verify_chain(conn).ok


# 2
def test_chain_links_and_independent_hash_recomputation(conn):
    add(conn, 6)
    rows = audit.list_entries(conn)
    assert [r["seq"] for r in rows] == list(range(1, 7))
    assert rows[0]["prev_hash"] == "0" * 64
    for before, after in itertools.pairwise(rows):
        assert after["prev_hash"] == before["entry_hash"]
    for row in rows:
        assert row["entry_hash"] == my_hash(row)


# 3
def test_verify_ok_on_clean_mixed_chain_and_on_empty_log(conn):
    empty = audit.verify_chain(conn)
    assert empty.ok and empty.entries_checked == 0
    assert (empty.head_seq, empty.head_hash) == (0, audit.GENESIS)
    outcomes = ["allowed", "denied", "error", "info"]
    for i in range(20):
        audit.append_entry(conn, CLOCK, f"user_{i % 3}", ["analyst", "admin", "system"][i % 3],
                           ["permission_check", "user_registered"][i % 2], f"s{i}",
                           {"n": i, "items": list(range(i))}, outcomes[i % 4], {"i": i})  # fmt: skip
    result = audit.verify_chain(conn)
    assert result.ok and result.triggers_ok
    assert result.entries_checked == count_rows(conn) == 20
    assert (result.head_seq, result.head_hash) == audit.get_chain_head(conn)


# 4
def test_at_is_the_pretend_clock_instant(conn):
    add(conn, 1)
    other = PretendClock(datetime(2018, 3, 5, 14, 7, 9, 123456))
    add(conn, 1, clock=other)
    rows = audit.list_entries(conn)
    assert rows[0]["at"] == CLOCK.now().strftime("%Y-%m-%dT%H:%M:%S")
    assert rows[1]["at"] == other.now().strftime("%Y-%m-%dT%H:%M:%S")
    assert rows[0]["at"] != rows[1]["at"]


# 5
def test_secrets_are_redacted_everywhere(tmp_path):
    path = tmp_path / "secret.sqlite"
    conn = open_app_db(path)
    secret = "sk-THIS-IS-A-FAKE-SECRET-12345"
    inputs = {"api_key": secret, "Authorization": f"Bearer {secret}",
              "nested": {"deeper": [{"refresh_TOKEN": secret}]}, "plain": "visible"}  # fmt: skip
    audit.append_entry(conn, CLOCK, "tester", "admin", "e", "s", inputs, "info",
                       {"Password": secret, "x": 1})  # fmt: skip
    row = audit.list_entries(conn)[0]
    stored = json.loads(row["inputs_json"])
    assert stored["api_key"] == "[REDACTED]"
    assert stored["Authorization"] == "[REDACTED]"
    assert stored["nested"]["deeper"][0]["refresh_TOKEN"] == "[REDACTED]"
    assert stored["plain"] == "visible"
    assert json.loads(row["result_json"])["Password"] == "[REDACTED]"
    assert audit.verify_chain(conn).ok
    conn.close()
    assert secret.encode("utf-8") not in path.read_bytes()


# 6
def test_size_cap_marker_for_inputs_and_results(conn):
    big_inputs = {"blob": "x" * 5000}
    big_result = {"rows": list(range(3000))}
    add(conn, 1, inputs=big_inputs, result=big_result)
    row = audit.list_entries(conn)[0]
    for column, value in (("inputs_json", big_inputs), ("result_json", big_result)):
        full = my_canonical(value)
        assert len(full) > 4000
        marker = json.loads(row[column])
        assert marker == {"length": len(full), "truncated": True,
                          "sha256": hashlib.sha256(full.encode("utf-8")).hexdigest()}  # fmt: skip
    assert audit.verify_chain(conn).ok


def test_text_of_exactly_the_limit_is_kept(conn):
    # {"a":"..."} has 8 characters around the value
    value = {"a": "y" * (4000 - 8)}
    assert len(my_canonical(value)) == 4000
    add(conn, 1, inputs=value)
    assert audit.list_entries(conn)[0]["inputs_json"] == my_canonical(value)


# 7
def test_unicode_round_trips_and_verifies(conn):
    value = {"hindi": "देर से डिलीवरी", "pt": "Entrega atrasada em São Paulo, coração"}
    add(conn, 1, inputs=value, result={"note": "पूरा हुआ"})
    row = audit.list_entries(conn)[0]
    assert json.loads(row["inputs_json"]) == value
    assert json.loads(row["result_json"]) == {"note": "पूरा हुआ"}
    assert row["inputs_json"].isascii()
    assert audit.verify_chain(conn).ok


def test_allowed_conversions_and_unsupported_types(conn):
    value = {"role": Role.admin, "d": date(2017, 11, 27), "t": datetime(2017, 11, 27, 9, 5),
             "amount": Decimal("12.50"), "pair": (1, 2)}  # fmt: skip
    add(conn, 1, inputs=value)
    stored = json.loads(audit.list_entries(conn)[0]["inputs_json"])
    assert stored == {"role": "admin", "d": "2017-11-27", "t": "2017-11-27T09:05:00",
                      "amount": "12.50", "pair": [1, 2]}  # fmt: skip
    before = count_rows(conn)
    for bad in ({"s": {1, 2}}, {"o": object()}, {"b": b"bytes"}, {1: "int key"}):
        with pytest.raises(TypeError):
            add(conn, 1, inputs=bad)
    assert count_rows(conn) == before
    assert audit.verify_chain(conn).ok


# 8
def test_sql_injection_text_is_stored_literally(conn):
    evil = "x'); DROP TABLE audit_log; --"
    add(conn, 1, inputs={"q": evil}, result={"r": evil})
    row = audit.list_entries(conn)[0]
    assert json.loads(row["inputs_json"]) == {"q": evil}
    clock = CLOCK
    users.bootstrap_demo_users(conn, clock)
    new = users.User(user_id="evil_name", display_name="Robert'); DROP TABLE users;--",
                     role=Role.analyst)  # fmt: skip
    users.register_user(conn, clock, "admin_kiran", new)
    assert users.get_user(conn, "evil_name").display_name == new.display_name
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"audit_log", "users"} <= tables
    assert audit.verify_chain(conn).ok


# 9
def test_transaction_rules(conn):
    add(conn, 2)
    conn.execute("BEGIN IMMEDIATE")
    with pytest.raises(audit.AuditTransactionError):
        add(conn, 1)
    conn.execute("ROLLBACK")
    with pytest.raises(audit.AuditTransactionError):
        audit.append_entry_in_transaction(conn, CLOCK, "t", "admin", "e", "s", {}, "info", {})
    # an entry written inside a transaction that is then rolled back leaves nothing
    head = audit.get_chain_head(conn)
    conn.execute("BEGIN IMMEDIATE")
    audit.append_entry_in_transaction(conn, CLOCK, "t", "admin", "e", "s", {}, "info", {})
    conn.execute("ROLLBACK")
    assert count_rows(conn) == 2
    assert audit.get_chain_head(conn) == head
    assert audit.verify_chain(conn).ok


def test_bad_outcome_is_rejected_and_nothing_is_written(conn):
    with pytest.raises(ValueError):
        add(conn, 1, outcome="maybe")
    assert count_rows(conn) == 0
    assert not conn.in_transaction
