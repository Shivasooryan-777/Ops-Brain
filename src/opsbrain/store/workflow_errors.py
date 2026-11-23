"""The typed errors of the approval workflow. Each error has a short text `code`.

The code is what the audit log records and what tests check, for example "self_approval".
Permission denials are NOT here: they stay the PermissionDeniedError of permissions.py.
"""


class WorkflowError(Exception):
    """Base class. `code` says exactly which rule refused the request."""

    default_code = "workflow_error"

    def __init__(self, message: str, code: str | None = None):
        super().__init__(message)
        self.code = code or self.default_code


class OrderNotFoundError(WorkflowError):
    default_code = "order_not_found"


class ActionRefusedError(WorkflowError):
    """Wraps the ontology's errors. Codes: unknown_action, stage_not_allowed,
    role_not_allowed, invalid_input."""

    default_code = "invalid_input"


class CompensationCapError(WorkflowError):
    """Codes: compensation_cap_exceeded, order_value_unknown."""

    default_code = "compensation_cap_exceeded"


class DuplicatePendingProposalError(WorkflowError):
    default_code = "duplicate_pending"


class ProposalNotFoundError(WorkflowError):
    default_code = "proposal_not_found"


class ProposalNotPendingError(WorkflowError):
    """The code is the proposal's current status, for example "executed"."""

    default_code = "not_pending"


class ProposalExpiredError(ProposalNotPendingError):
    """The proposal expired (its status is, or has just become, "expired")."""

    default_code = "expired"


class SelfApprovalError(WorkflowError):
    default_code = "self_approval"


class StaleProposalError(WorkflowError):
    """The order's stage no longer allows the action. Carries both stages (as text)."""

    default_code = "stage_changed"

    def __init__(self, message: str, stage_then: str, stage_now: str):
        super().__init__(message)
        self.stage_then = stage_then
        self.stage_now = stage_now


class NoChangeError(WorkflowError):
    default_code = "no_change"


class IdempotencyKeyReuseError(WorkflowError):
    default_code = "idempotency_key_reused"


class RollbackNotAllowedError(WorkflowError):
    """Codes: already_rolled_back, action_not_found."""

    default_code = "already_rolled_back"


class RollbackConflictError(WorkflowError):
    default_code = "overlay_changed"
