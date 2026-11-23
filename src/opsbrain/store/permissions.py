"""Permission checks, enforced in code (business rule 6.8), never decided by model text.

Deny by default: a role may do something ONLY if the matrix below lists it.
authorize() logs every DENIED attempt and writes nothing on success (the calling tool logs
the call and its result). It fails closed: if the denial cannot be logged, it still denies.
"""

from pydantic import BaseModel, ConfigDict

from opsbrain.ontology.actions import Role
from opsbrain.store import audit, users

# Who may do what. Anything not listed here is denied.
PERMISSION_MATRIX = {
    # everyone may read the data
    "read_data": frozenset({Role.analyst, Role.ops_manager, Role.admin}),
    # the analyst is read-only (rules 6.5 / 6.8), so only managers and admins propose
    "propose_action": frozenset({Role.ops_manager, Role.admin}),
    # approving is a manager's job (the analyst is read-only)
    "approve_action": frozenset({Role.ops_manager, Role.admin}),
    # least privilege: analysts do not need the audit log
    "view_audit": frozenset({Role.ops_manager, Role.admin}),
    # least privilege: only the admin manages users
    "manage_users": frozenset({Role.admin}),
}

# The three reason codes of a denial.
UNKNOWN_USER = "unknown_user"
INACTIVE_USER = "inactive_user"
ROLE_NOT_ALLOWED = "role_not_allowed"

# The actor_role written in the log when the user does not exist.
UNKNOWN_ROLE = "unknown"


# ---------------------------------------------------------------- errors


class AccessError(Exception):
    """Base class of the permission errors (Python already has a built-in PermissionError)."""


class UnknownPermissionError(AccessError):
    """The permission name is not in the matrix. A code bug, not an attempt: nothing is logged."""


class PermissionDeniedError(AccessError):
    """The user may not do this. `reason` is unknown_user, inactive_user or role_not_allowed."""

    def __init__(self, reason: str, message: str):
        super().__init__(message)
        self.reason = reason


# ---------------------------------------------------------------- the check


class Principal(BaseModel):
    """The user who passed a permission check, with the role taken from the stored user row."""

    model_config = ConfigDict(frozen=True)

    user_id: str
    role: Role


def role_allows(role, permission: str) -> bool:
    """True only if the matrix lists this role for this permission (deny by default)."""
    if permission not in PERMISSION_MATRIX:
        raise UnknownPermissionError(f"Unknown permission: {permission!r}")
    return role in PERMISSION_MATRIX[permission]


def _deny(conn, clock, actor_user_id, actor_role, permission, subject, inputs, reason):
    """Log ONE denied entry, then raise PermissionDeniedError (even if the logging fails)."""
    error = PermissionDeniedError(reason, f"{permission} denied for {actor_user_id!r}: {reason}")
    try:
        audit.append_entry(
            conn, clock, actor_user_id, actor_role, "permission_check",
            f"{permission}:{subject}", inputs, "denied", {"reason": reason},
        )  # fmt: skip
    except Exception as log_error:
        # Fail closed: a logging error can never turn a denial into an allow.
        raise error from log_error
    raise error


def authorize(conn, clock, user_id, permission: str, subject: str, inputs=None) -> Principal:
    """Allow or deny, using ONLY the stored user row and the matrix.

    Nothing inside `inputs` (for example a "role" key) is ever looked at for the decision;
    inputs are only copied into the log of a denial.
    """
    if permission not in PERMISSION_MATRIX:
        raise UnknownPermissionError(f"Unknown permission: {permission!r}")

    user = users.get_user(conn, user_id)
    if user is None:
        _deny(conn, clock, user_id, UNKNOWN_ROLE, permission, subject, inputs, UNKNOWN_USER)
    role = user.role.value
    if not user.is_active:
        _deny(conn, clock, user_id, role, permission, subject, inputs, INACTIVE_USER)
    if not role_allows(user.role, permission):
        _deny(conn, clock, user_id, role, permission, subject, inputs, ROLE_NOT_ALLOWED)
    return Principal(user_id=user.user_id, role=user.role)
