"""B2 boundaries: refusals are typed so callers never have to guess."""

from __future__ import annotations


class LedgerError(RuntimeError):
    code = "ledger_error"


class StoreError(LedgerError):
    code = "store_error"


class StorageUnsafe(StoreError):
    code = "storage_unsafe"


class WorkspaceMismatch(StoreError):
    code = "workspace_mismatch"


class UnknownTask(StoreError):
    code = "unknown_task"


class BatchReplayConflict(StoreError):
    code = "batch_replay_conflict"


class BatchWriteFailed(StoreError):
    code = "batch_write_failed"


class UntrustedField(StoreError):
    code = "untrusted_field"


class DriverRefused(StoreError):
    code = "driver_refused"


class PaidSourceRefused(StoreError):
    code = "paid_source_refused"


class UnsupportedPlatform(StoreError):
    code = "unsupported_platform"


class JudgmentProtected(StoreError):
    """A technical-failure write-back was refused because a human decision or a
    delivery record already exists for that lead and content revision."""

    code = "judgment_protected"


class HumanApprovalRequired(StoreError):
    """No explicit human decision exists for the content revision in question."""

    code = "human_approval_required"


class UnauthorizedActor(StoreError):
    """A model, queue replay or request body tried to act as the reviewer."""

    code = "unauthorized_actor"


class ReviewRejected(StoreError):
    """A review action that cannot be applied to the requested lead or version."""

    code = "review_rejected"


class ReviewConflict(StoreError):
    """A different human decision already exists for the same revision."""

    code = "review_conflict"


class AmbiguousReply(StoreError):
    """A reply that cannot be tied to exactly one workspace, message and entry."""

    code = "ambiguous_reply"


class AuthorizationRequired(StoreError):
    """A delivery was attempted without a live, matching human authorization."""

    code = "authorization_required"


class AuthorizationInvalid(StoreError):
    """An authorization request or record does not match its bound content."""

    code = "authorization_invalid"


class DeliveryRefused(StoreError):
    """A delivery was suppressed because a pre-send check failed."""

    code = "delivery_refused"


class FeedbackInvalid(StoreError):
    """A feedback reply cannot be tied to a real delivery and its message."""

    code = "feedback_invalid"
