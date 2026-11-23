"""Create the app database (audit log and users) with demo data, ONCE.

Run with: .venv/Scripts/python scripts/init_app_db.py
- Creates data/app/opsbrain_app.sqlite with the pretend clock at DEMO_NOW.
- Adds the four fake demo users (bootstrap_demo_users).
- Makes three demonstration calls so the log has denied and info entries:
  the analyst tries propose_action, an unknown user tries read_data, and the admin registers
  one extra user.
- Prints the verify_chain result and the chain head (write the head down as an anchor).
If the database file already exists it prints a message and exits WITHOUT changing anything.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from opsbrain import config
from opsbrain.clock import PretendClock
from opsbrain.ontology.actions import Role
from opsbrain.store import audit, users
from opsbrain.store.app_db import open_app_db
from opsbrain.store.permissions import PermissionDeniedError, authorize

# The extra (fake) user the admin registers in the demonstration.
EXTRA_USER = users.User(
    user_id="analyst_tara", display_name="Tara (demo analyst, fake)", role=Role.analyst
)


def try_authorize(conn, clock, user_id, permission, subject) -> None:
    """Call authorize and print what happened (a denial is expected in this demo)."""
    try:
        principal = authorize(conn, clock, user_id, permission, subject, {"demo": True})
        print(f"  {user_id} -> {permission}: allowed as {principal.role.value}")
    except PermissionDeniedError as denied:
        print(f"  {user_id} -> {permission}: DENIED ({denied.reason}), logged")


def main() -> int:
    path = config.APP_DB_PATH
    if path.exists():
        print(f"The app database already exists: {path}")
        print("Nothing was changed or deleted. Use scripts/verify_audit.py to check it.")
        return 1

    clock = PretendClock(config.DEMO_NOW)
    conn = open_app_db(path)
    try:
        users.bootstrap_demo_users(conn, clock)
        print(f"Created {path} with {len(users.DEMO_USERS)} demo users.")
        print("Demonstration calls:")
        try_authorize(conn, clock, "analyst_asha", "propose_action", "demo_order")
        try_authorize(conn, clock, "ghost_user", "read_data", "demo_order")
        users.register_user(conn, clock, "admin_kiran", EXTRA_USER)
        print(f"  admin_kiran registered {EXTRA_USER.user_id} ({EXTRA_USER.role.value})")

        result = audit.verify_chain(conn)
        head_seq, head_hash = audit.get_chain_head(conn)
    finally:
        conn.close()

    print("verify_chain:")
    for name, value in result.model_dump().items():
        print(f"  {name}: {value}")
    print(f"Chain head (write this down as the anchor): seq={head_seq} hash={head_hash}")
    return 0 if result.ok else 2


if __name__ == "__main__":
    sys.exit(main())
