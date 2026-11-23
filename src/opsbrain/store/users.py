"""Users and their roles, stored in the app SQLite database.

The roles are the Role enum of the ontology (analyst, ops_manager, admin).
bootstrap_demo_users is the ONLY way to add users without a permission check; register_user
always goes through authorize(). A user row and its audit entry are written in one transaction.
"""

from typing import Annotated

from pydantic import BaseModel, ConfigDict, StringConstraints

from opsbrain.ontology.actions import Role
from opsbrain.store import audit

# The roles allowed in the users table, built from the Role enum (fixed code constants).
_ROLE_LIST = ", ".join(f"'{role.value}'" for role in Role)

SCHEMA_STATEMENTS = (
    f"""CREATE TABLE IF NOT EXISTS users (
        user_id TEXT PRIMARY KEY,
        display_name TEXT NOT NULL,
        role TEXT NOT NULL CHECK (role IN ({_ROLE_LIST})),
        is_active INTEGER NOT NULL CHECK (is_active IN (0, 1))
    )""",
)

# The actor written in the audit log for the bootstrap (no human did it).
SYSTEM_ACTOR = "system"

UserId = Annotated[str, StringConstraints(pattern=r"^[a-z0-9_]{3,40}$")]
DisplayName = Annotated[str, StringConstraints(min_length=1, max_length=80)]


class User(BaseModel):
    """One user. user_id: 3 to 40 lowercase letters, digits or underscores."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    user_id: UserId
    display_name: DisplayName
    role: Role
    is_active: bool = True


# All clearly fake people, for the demo and the tests.
DEMO_USERS = (
    User(user_id="analyst_asha", display_name="Asha (demo analyst, fake)", role=Role.analyst),
    User(user_id="manager_ravi", display_name="Ravi (demo manager, fake)", role=Role.ops_manager),
    User(user_id="manager_meera", display_name="Meera (demo manager, fake)", role=Role.ops_manager),
    User(user_id="admin_kiran", display_name="Kiran (demo admin, fake)", role=Role.admin),
)


# ---------------------------------------------------------------- errors


class UserError(Exception):
    """Base class of the user errors."""


class UsersAlreadyExistError(UserError):
    """bootstrap_demo_users was called but the users table is not empty."""


class DuplicateUserError(UserError):
    """A user with this user_id already exists."""


# ---------------------------------------------------------------- helpers


def _user_as_inputs(user: User) -> dict:
    """The user's fields as a plain dict, for the audit entry."""
    return {
        "user_id": user.user_id,
        "display_name": user.display_name,
        "role": user.role.value,
        "is_active": user.is_active,
    }


def _insert_user_and_log(conn, clock, user: User, actor_user_id: str, actor_role: str) -> None:
    """Insert the user row and its audit entry. The caller holds the open transaction."""
    conn.execute(
        "INSERT INTO users (user_id, display_name, role, is_active) VALUES (?, ?, ?, ?)",
        (user.user_id, user.display_name, user.role.value, int(user.is_active)),
    )
    audit.append_entry_in_transaction(
        conn, clock, actor_user_id, actor_role, "user_registered", user.user_id,
        _user_as_inputs(user), "info", {"registered": True},
    )  # fmt: skip


def _run_in_transaction(conn, work) -> None:
    """Run work() inside BEGIN IMMEDIATE ... COMMIT; roll back and re-raise on any error."""
    if conn.in_transaction:
        raise audit.AuditTransactionError("A transaction is already open.")
    conn.execute("BEGIN IMMEDIATE")
    try:
        work()
        conn.execute("COMMIT")
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise


# ---------------------------------------------------------------- public functions


def get_user(conn, user_id) -> User | None:
    """The stored user, or None if there is no such user."""
    row = conn.execute(
        "SELECT user_id, display_name, role, is_active FROM users WHERE user_id = ?", (user_id,)
    ).fetchone()
    if row is None:
        return None
    return User(user_id=row[0], display_name=row[1], role=Role(row[2]), is_active=bool(row[3]))


def bootstrap_demo_users(conn, clock) -> None:
    """Add the four demo users to an EMPTY users table (no permission check: nobody exists yet).

    All four users and their four audit entries are written in one transaction.
    """

    def work():
        count = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        if count != 0:
            raise UsersAlreadyExistError(f"The users table already has {count} users.")
        for user in DEMO_USERS:
            _insert_user_and_log(conn, clock, user, SYSTEM_ACTOR, SYSTEM_ACTOR)

    _run_in_transaction(conn, work)


def register_user(conn, clock, acting_user_id: str, new_user: User) -> None:
    """Add a user. The acting user needs the manage_users permission (checked by authorize)."""
    # Imported here because permissions.py imports this module (avoids a circular import).
    from opsbrain.store.permissions import authorize

    principal = authorize(
        conn, clock, acting_user_id, "manage_users", new_user.user_id, _user_as_inputs(new_user)
    )

    def work():
        if get_user(conn, new_user.user_id) is not None:
            raise DuplicateUserError(f"User {new_user.user_id!r} already exists.")
        _insert_user_and_log(conn, clock, new_user, principal.user_id, principal.role.value)

    _run_in_transaction(conn, work)
