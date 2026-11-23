"""The ONE place where the project opens the app SQLite database (audit log and users).

The path guards are reused from config.py (drive C:) and store/db.py (inside the project).
The connection is in autocommit mode (isolation_level=None): every write uses an explicit
BEGIN IMMEDIATE ... COMMIT, so we always know exactly where a transaction starts and ends.
"""

import sqlite3
from pathlib import Path

from opsbrain import config
from opsbrain.store import audit, users
from opsbrain.store.db import _is_inside
from opsbrain.store.workflow_schema import create_workflow_schema


class ProtectedPathError(ValueError):
    """The app database may not be placed inside a protected data folder."""


def _checked_path(db_path) -> Path:
    """The resolved path, after refusing drive C:, anything outside the project, and the
    protected data folders (raw data, synthetic exports, hidden truth). Nothing is created."""
    # Check the drive BEFORE resolving, so nothing on C: is ever looked at.
    config.check_not_on_drive_c(Path(db_path).absolute())
    path = Path(db_path).resolve()
    if not _is_inside(path, config.PROJECT_ROOT):
        raise ValueError(f"Refusing to open {path}: it is outside the project folder.")
    for folder in config.PROTECTED_DATA_DIRS:
        if _is_inside(path, folder.resolve()):
            raise ProtectedPathError(f"Refusing to open {path}: it is in a protected folder.")
    return path


def create_schema(conn) -> None:
    """Create the tables and triggers if they are missing. Safe to run again (idempotent)."""
    if conn.in_transaction:
        raise audit.AuditTransactionError("create_schema opens its own transaction.")
    conn.execute("BEGIN IMMEDIATE")
    try:
        for statement in audit.SCHEMA_STATEMENTS + users.SCHEMA_STATEMENTS:
            conn.execute(statement)
        create_workflow_schema(conn)  # proposals, actions taken, overlay (Session 3.2)
        conn.execute("COMMIT")
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise


def open_app_db(db_path=config.APP_DB_PATH, read_only: bool = False) -> sqlite3.Connection:
    """Open the app database safely.

    read_only=False: creates the folder, the file and the schema if missing.
    read_only=True: the file must already exist; nothing is created or written.
    """
    path = _checked_path(db_path)
    if read_only:
        if not path.is_file():
            raise FileNotFoundError(f"App database not found: {path}")
        conn = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, isolation_level=None)
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(path), isolation_level=None)
    conn.execute("PRAGMA foreign_keys = ON")
    # With recursive triggers ON, the delete trigger also fires when INSERT OR REPLACE would
    # silently remove an existing row because of the UNIQUE entry_hash.
    conn.execute("PRAGMA recursive_triggers = ON")
    if not read_only:
        create_schema(conn)
    return conn
