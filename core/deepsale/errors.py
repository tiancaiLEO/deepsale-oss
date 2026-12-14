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
