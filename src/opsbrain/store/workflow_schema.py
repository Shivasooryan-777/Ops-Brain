"""The tables of the approval workflow (Session 3.2): proposals, actions taken, order overlay.

No column reads a clock: every time is written by the code from the PretendClock.
Nothing is ever deleted from proposals or actions_taken (two triggers block DELETE); their
status changes are allowed, and every change is also an entry in the audit log.
The order overlay is OUR simulated record of what the actions did; the Olist data is never changed.
"""

PROPOSAL_STATUSES = ("pending", "executed", "rejected", "expired", "blocked")
ACTION_STATUSES = ("executed", "rolled_back")

_PROPOSAL_STATUS_LIST = ", ".join(f"'{s}'" for s in PROPOSAL_STATUSES)
_ACTION_STATUS_LIST = ", ".join(f"'{s}'" for s in ACTION_STATUSES)

# f-strings here only use the fixed code constants above, never user input.
WORKFLOW_SCHEMA_STATEMENTS = (
    f"""CREATE TABLE IF NOT EXISTS proposals (
        proposal_id INTEGER PRIMARY KEY,
        action_name TEXT NOT NULL,
        order_id TEXT NOT NULL,
        params_json TEXT NOT NULL,
        reason TEXT NOT NULL,
        proposed_by TEXT NOT NULL,
        proposer_role TEXT NOT NULL,
        proposed_at TEXT NOT NULL,
        expires_at TEXT NOT NULL,
        stage_at_proposal TEXT NOT NULL,
        status TEXT NOT NULL CHECK (status IN ({_PROPOSAL_STATUS_LIST})),
        decided_by TEXT,
        decided_at TEXT,
        decision_code TEXT
    )""",
    # At most one PENDING proposal per order and action.
    """CREATE UNIQUE INDEX IF NOT EXISTS proposals_one_pending
        ON proposals (order_id, action_name) WHERE status = 'pending'""",
    f"""CREATE TABLE IF NOT EXISTS actions_taken (
        action_id INTEGER PRIMARY KEY,
        proposal_id INTEGER NOT NULL UNIQUE,
        idempotency_key TEXT NOT NULL UNIQUE,
        action_name TEXT NOT NULL,
        order_id TEXT NOT NULL,
        approved_by TEXT NOT NULL,
        executed_at TEXT NOT NULL,
        diff_json TEXT NOT NULL,
        status TEXT NOT NULL CHECK (status IN ({_ACTION_STATUS_LIST})),
        rolled_back_by TEXT,
        rolled_back_at TEXT
    )""",
    """CREATE TABLE IF NOT EXISTS order_overlay (
        order_id TEXT PRIMARY KEY,
        review_flagged INTEGER NOT NULL DEFAULT 0 CHECK (review_flagged IN (0, 1)),
        seller_nudge_count INTEGER NOT NULL DEFAULT 0 CHECK (seller_nudge_count >= 0),
        customer_warned INTEGER NOT NULL DEFAULT 0 CHECK (customer_warned IN (0, 1)),
        compensation_offered_brl TEXT
    )""",
    """CREATE TRIGGER IF NOT EXISTS proposals_no_delete BEFORE DELETE ON proposals
    BEGIN
        SELECT RAISE(ABORT, 'proposals are never deleted');
    END""",
    """CREATE TRIGGER IF NOT EXISTS actions_taken_no_delete BEFORE DELETE ON actions_taken
    BEGIN
        SELECT RAISE(ABORT, 'actions_taken rows are never deleted');
    END""",
)


def create_workflow_schema(conn) -> None:
    """Create the workflow tables, index and triggers if missing (idempotent).

    Called at the end of app_db.create_schema, inside its transaction.
    """
    for statement in WORKFLOW_SCHEMA_STATEMENTS:
        conn.execute(statement)
