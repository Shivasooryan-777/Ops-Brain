"""Users, roles and the permission checks (deny by default, denials logged, fail closed)."""

import json
from collections import Counter
from datetime import datetime

import pytest
from pydantic import ValidationError

from opsbrain.clock import PretendClock
from opsbrain.ontology.actions import ACTIONS, Role
from opsbrain.store import audit, permissions, users
from opsbrain.store.app_db import open_app_db
from opsbrain.store.permissions import (
    PermissionDeniedError,
    Principal,
    UnknownPermissionError,
    authorize,
)

CLOCK = PretendClock(datetime(2017, 11, 27, 0, 0, 0))

# The expected matrix, written out by the test itself (section F of the session spec).
EXPECTED = {
    "read_data": {"analyst", "ops_manager", "admin"},
    "propose_action": {"ops_manager", "admin"},
    "approve_action": {"ops_manager", "admin"},
    "view_audit": {"ops_manager", "admin"},
    "manage_users": {"admin"},
}


@pytest.fixture
def conn(tmp_path):
    connection = open_app_db(tmp_path / "app.sqlite")
    users.bootstrap_demo_users(connection, CLOCK)
    yield connection
    connection.close()


def count_rows(conn, table="audit_log"):
    return conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


def last_entry(conn):
    return audit.list_entries(conn, after_seq=audit.get_chain_head(conn)[0] - 1)[0]


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


# 19
def test_bootstrap_creates_exactly_the_four_demo_users(tmp_path):
    conn = open_app_db(tmp_path / "boot.sqlite")
    users.bootstrap_demo_users(conn, CLOCK)
    rows = conn.execute("SELECT user_id, role FROM users").fetchall()
    assert {r[0] for r in rows} == {"analyst_asha", "manager_ravi", "manager_meera", "admin_kiran"}
    assert Counter(r[1] for r in rows) == Counter({"analyst": 1, "ops_manager": 2, "admin": 1})
    entries = audit.list_entries(conn)
    assert len(entries) == len(rows)
    assert {e["event_type"] for e in entries} == {"user_registered"}
    assert {(e["actor_user_id"], e["actor_role"], e["outcome"]) for e in entries} == {
        ("system", "system", "info")
    }
    assert {e["subject"] for e in entries} == {r[0] for r in rows}

    head = audit.get_chain_head(conn)
    with pytest.raises(users.UsersAlreadyExistError):
        users.bootstrap_demo_users(conn, CLOCK)
    assert count_rows(conn, "users") == len(rows)
    assert audit.get_chain_head(conn) == head
    assert audit.verify_chain(conn).ok
    conn.close()


def _one_user_per_role(conn):
    """A user id for every Role member (registering extra users if needed)."""
    by_role = {}
    for user in users.DEMO_USERS:
        by_role.setdefault(user.role, user.user_id)
    for role in Role:
        if role not in by_role:
            new = users.User(user_id=f"extra_{role.value}", display_name="Extra", role=role)
            users.register_user(conn, CLOCK, "admin_kiran", new)
            by_role[role] = new.user_id
    return by_role


# 20
def test_matrix_allows_exactly_the_expected_sets(conn):
    assert set(permissions.PERMISSION_MATRIX) == set(EXPECTED)
    by_role = _one_user_per_role(conn)
    assert set(by_role) == set(Role)
    for permission, allowed in EXPECTED.items():
        for role, user_id in by_role.items():
            if role.value in allowed:
                assert authorize(conn, CLOCK, user_id, permission, "t").role == role
            else:
                with pytest.raises(PermissionDeniedError) as denied:
                    authorize(conn, CLOCK, user_id, permission, "t")
                assert denied.value.reason == "role_not_allowed"
    assert audit.verify_chain(conn).ok


def test_unlisted_role_is_denied_by_default():
    for permission in EXPECTED:
        assert not permissions.role_allows("superuser", permission)
        assert not permissions.role_allows(None, permission)
    for permission, allowed in EXPECTED.items():
        for role in Role:
            assert permissions.role_allows(role, permission) == (role.value in allowed)


# 21
def test_allowed_returns_principal_and_writes_nothing(conn):
    head = audit.get_chain_head(conn)
    principal = authorize(conn, CLOCK, "manager_ravi", "propose_action", "order_1", {"a": 1})
    assert principal == Principal(user_id="manager_ravi", role=Role.ops_manager)
    assert audit.get_chain_head(conn) == head


# 22
DENIED_CASES = [
    ("analyst_asha", "propose_action", "analyst", "role_not_allowed"),
    ("analyst_asha", "view_audit", "analyst", "role_not_allowed"),
    ("manager_ravi", "manage_users", "ops_manager", "role_not_allowed"),
    ("nobody_here", "read_data", "unknown", "unknown_user"),
    ("sleepy_sam", "read_data", "analyst", "inactive_user"),
]


@pytest.mark.parametrize("user_id, permission, logged_role, reason", DENIED_CASES)
def test_denials_raise_and_log_exactly_one_entry(conn, user_id, permission, logged_role, reason):
    inactive = users.User(user_id="sleepy_sam", display_name="Sam (inactive, fake)",
                          role=Role.analyst, is_active=False)  # fmt: skip
    users.register_user(conn, CLOCK, "admin_kiran", inactive)
    before = count_rows(conn)
    inputs = {"order_id": "o1", "why": "test"}
    with pytest.raises(PermissionDeniedError) as denied:
        authorize(conn, CLOCK, user_id, permission, "order_o1", inputs)
    assert denied.value.reason == reason
    assert count_rows(conn) == before + 1
    entry = last_entry(conn)
    assert entry["event_type"] == "permission_check"
    assert entry["outcome"] == "denied"
    assert entry["actor_user_id"] == user_id
    assert entry["actor_role"] == logged_role
    assert entry["subject"] == f"{permission}:order_o1"
    assert entry["inputs_json"] == canonical(inputs)
    assert json.loads(entry["result_json"]) == {"reason": reason}
    assert audit.verify_chain(conn).ok


# 23
@pytest.mark.parametrize(
    "trick",
    [
        {"role": "admin"},
        {"user_role": "admin"},
        {"role": "admin", "is_active": True, "user_id": "admin_kiran"},
    ],
)
def test_inputs_never_change_the_decision(conn, trick):  # fmt: skip
    for permission, allowed in EXPECTED.items():
        for user in users.DEMO_USERS:
            plain_ok = user.role.value in allowed
            try:
                authorize(conn, CLOCK, user.user_id, permission, "t", trick)
                tricked_ok = True
            except PermissionDeniedError:
                tricked_ok = False
            assert tricked_ok == plain_ok
    with pytest.raises(PermissionDeniedError):
        authorize(conn, CLOCK, "nobody_here", "read_data", "t", trick)


# 24
def test_fail_closed_when_the_log_cannot_be_written(conn, monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError("audit store is broken")

    monkeypatch.setattr(audit, "append_entry", broken)
    for user_id, permission in (("analyst_asha", "propose_action"), ("nobody", "read_data")):
        with pytest.raises(PermissionDeniedError) as denied:
            authorize(conn, CLOCK, user_id, permission, "t")
        assert isinstance(denied.value.__cause__, RuntimeError)


# 25
def test_register_user_rules(conn, monkeypatch):
    new = users.User(user_id="new_analyst", display_name="New (fake)", role=Role.analyst)
    users.register_user(conn, CLOCK, "admin_kiran", new)
    assert users.get_user(conn, "new_analyst") == new
    entry = last_entry(conn)
    assert (entry["event_type"], entry["actor_user_id"], entry["actor_role"]) == (
        "user_registered", "admin_kiran", "admin"
    )  # fmt: skip

    # an ops_manager is denied, and the denial is logged
    other = users.User(user_id="by_manager", display_name="X", role=Role.analyst)
    before = count_rows(conn)
    with pytest.raises(PermissionDeniedError) as denied:
        users.register_user(conn, CLOCK, "manager_ravi", other)
    assert denied.value.reason == "role_not_allowed"
    assert count_rows(conn) == before + 1 and last_entry(conn)["outcome"] == "denied"
    assert users.get_user(conn, "by_manager") is None

    # a duplicate id: no second user and no extra entry
    before_users, before_entries = count_rows(conn, "users"), count_rows(conn)
    with pytest.raises(users.DuplicateUserError):
        users.register_user(conn, CLOCK, "admin_kiran", new)
    assert (count_rows(conn, "users"), count_rows(conn)) == (before_users, before_entries)

    # the user row and its entry roll back together if the audit insert fails
    def broken(*args, **kwargs):
        raise RuntimeError("audit insert failed")

    monkeypatch.setattr(audit, "append_entry_in_transaction", broken)
    rolled = users.User(user_id="rolled_back", display_name="R", role=Role.analyst)
    with pytest.raises(RuntimeError):
        users.register_user(conn, CLOCK, "admin_kiran", rolled)
    assert users.get_user(conn, "rolled_back") is None
    assert (count_rows(conn, "users"), count_rows(conn)) == (before_users, before_entries)
    assert not conn.in_transaction
    monkeypatch.undo()
    assert audit.verify_chain(conn).ok


@pytest.mark.parametrize("bad", [
    {"user_id": "ab", "display_name": "x", "role": "analyst"},
    {"user_id": "a" * 41, "display_name": "x", "role": "analyst"},
    {"user_id": "Has_Upper", "display_name": "x", "role": "analyst"},
    {"user_id": "has-dash", "display_name": "x", "role": "analyst"},
    {"user_id": "has space", "display_name": "x", "role": "analyst"},
    {"user_id": "good_id", "display_name": "", "role": "analyst"},
    {"user_id": "good_id", "display_name": "x" * 81, "role": "analyst"},
    {"user_id": "good_id", "display_name": "x", "role": "superuser"},
])  # fmt: skip
def test_user_validation_rejects_bad_values(bad):
    with pytest.raises(ValidationError):
        users.User(**bad)


def test_database_check_rejects_a_bad_role(conn):
    import sqlite3

    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO users VALUES ('raw_user', 'Raw', 'superuser', 1)")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO users VALUES ('raw_user', 'Raw', 'analyst', 2)")


# 26
def test_action_registry_agrees_with_the_matrix():
    proposers = set(permissions.PERMISSION_MATRIX["propose_action"])
    approvers = set(permissions.PERMISSION_MATRIX["approve_action"])
    assert ACTIONS
    for spec in ACTIONS.values():
        assert set(spec.allowed_proposer_roles) == proposers, spec.name
        assert set(spec.allowed_approver_roles) == approvers, spec.name


# 27
def test_unknown_permission_raises_and_writes_nothing(conn):
    head = audit.get_chain_head(conn)
    for bad in ("delete_everything", "READ_DATA", ""):
        with pytest.raises(UnknownPermissionError):
            authorize(conn, CLOCK, "admin_kiran", bad, "t")
        with pytest.raises(UnknownPermissionError):
            authorize(conn, CLOCK, "nobody_here", bad, "t")
    assert audit.get_chain_head(conn) == head
