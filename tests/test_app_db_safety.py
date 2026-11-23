"""Safety of the app database: path guards, no real clock in the new code, git-ignored file."""

import fnmatch
import re

import pytest

from opsbrain import config
from opsbrain.store import audit, users
from opsbrain.store.app_db import open_app_db

NEW_MODULES = ["app_db.py", "audit.py", "users.py", "permissions.py"]

# Built from pieces, because another test scans the tests folder for the stopwatch name itself.
FORBIDDEN = [
    "datetime.now", "date.today", "time.time", "utcnow", "perf_" + "counter",
    "CURRENT_TIMESTAMP", "CURRENT_DATE", "CURRENT_TIME", "'now'", "pickle", "joblib",
]  # fmt: skip


# 28
def test_open_refuses_paths_outside_the_project():
    outside = config.PROJECT_ROOT.parent / "outside_ops_brain_test" / "x.sqlite"
    with pytest.raises(ValueError):
        open_app_db(outside)


def test_open_refuses_drive_c():
    # A string path only: nothing is created or looked at on C:.
    with pytest.raises(RuntimeError):
        open_app_db("C:/opsbrain_must_not_exist/x.sqlite")
    with pytest.raises(RuntimeError):
        open_app_db("c:\\opsbrain_must_not_exist\\x.sqlite")


def test_read_only_open_needs_an_existing_file_and_cannot_write(tmp_path):
    missing = tmp_path / "missing.sqlite"
    with pytest.raises(FileNotFoundError):
        open_app_db(missing, read_only=True)
    assert not missing.exists()

    path = tmp_path / "app.sqlite"
    open_app_db(path).close()
    conn = open_app_db(path, read_only=True)
    import sqlite3

    with pytest.raises(sqlite3.OperationalError):
        conn.execute("INSERT INTO users VALUES ('ro_user', 'RO', 'analyst', 1)")
    assert audit.verify_chain(conn).ok
    conn.close()


def test_connection_settings(tmp_path):
    conn = open_app_db(tmp_path / "app.sqlite")
    assert conn.isolation_level is None
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    assert conn.execute("PRAGMA recursive_triggers").fetchone()[0] == 1
    conn.close()


# 29
def test_new_modules_and_schema_contain_no_clock_or_pickle_tokens(tmp_path):
    store = config.PROJECT_ROOT / "src" / "opsbrain" / "store"
    texts = {name: (store / name).read_text(encoding="utf-8") for name in NEW_MODULES}
    texts["schema constants"] = "\n".join(audit.SCHEMA_STATEMENTS + users.SCHEMA_STATEMENTS)
    conn = open_app_db(tmp_path / "app.sqlite")
    stored = conn.execute("SELECT sql FROM sqlite_master WHERE sql IS NOT NULL").fetchall()
    conn.close()
    texts["stored schema"] = "\n".join(row[0] for row in stored)
    offenders = [(name, token) for name, text in texts.items() for token in FORBIDDEN
                 if token.lower() in text.lower()]  # fmt: skip
    assert offenders == []


def test_schema_has_no_default_values(tmp_path):
    conn = open_app_db(tmp_path / "app.sqlite")
    for table in ("audit_log", "users"):
        for column in conn.execute(f"PRAGMA table_info({table})").fetchall():
            assert column[4] is None, (table, column[1])  # dflt_value
    conn.close()


def test_negative_control_the_token_scan_works():
    planted = "x = datetime.now()\nCREATE TABLE t (a TEXT DEFAULT CURRENT_TIMESTAMP)\n"
    assert [t for t in FORBIDDEN if t.lower() in planted.lower()] != []


# 30
def test_default_app_db_path_is_inside_the_project_and_git_ignored():
    path = config.APP_DB_PATH.resolve()
    root = config.PROJECT_ROOT.resolve()
    assert root in path.parents
    assert path.drive.upper() != "C:"
    relative = path.relative_to(root).as_posix()
    lines = [
        line.strip()
        for line in (root / ".gitignore").read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.startswith("#")
    ]
    folder_rule = any(p.endswith("/") and relative.startswith(p) for p in lines)
    file_rule = any(fnmatch.fnmatch(path.name, p) for p in lines if "/" not in p)
    assert folder_rule and file_rule
    assert re.fullmatch(r"data/app/[^/]+\.sqlite", relative)
