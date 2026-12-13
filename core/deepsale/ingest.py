"""The production ingest entry: driver → adapter → signal → one atomic batch."""

from __future__ import annotations

import hashlib
import json

from .errors import (
    DriverRefused,
    PaidSourceRefused,
    UnknownTask,
    UnsupportedPlatform,
    UntrustedField,
    WorkspaceMismatch,
)
from .models import content_hash, validate_identifier
from .store import Store


def _required(document, name: str, error) -> str:
    if not isinstance(document, dict):
        raise error("not_an_object")
    try:
        return validate_identifier(document.get(name), name)
    except ValueError as failure:
        raise error(str(failure)) from None


def _signal_document(signal) -> dict:
    return {
        "observation_id": signal.observation_id,
        "driver_id": signal.driver_id,
        "platform": signal.locator.platform,
        "object_type": signal.locator.object_type,
        "stable_source_id": signal.locator.stable_source_id,
        "parent_stable_source_id": signal.parent_stable_source_id,
        "canonical_url": signal.canonical_url,
        "author_id": signal.author_id,
        "author_display": signal.author_display,
        "published_at": signal.published_at,
        "observed_at": signal.observed_at,
        "city": signal.city,
        "text": signal.text,
        "extended": signal.extended,
        "content_hash": content_hash(signal.text, signal.city, signal.extended),
    }


def _manifest(task: dict, batch: dict, signals: list) -> str:
    document = {
        "task": task,
        "batch": batch,
        "items": [_signal_document(signal) for signal in signals],
    }
    payload = json.dumps(document, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def ingest_batch(store: Store, task: dict, batch: dict, drivers: list, adapters: dict) -> dict:
    """Ingest one batch through the same path for every platform.

    Authorization comes from the trusted workspace binding and the database
    owner, never from the task payload: the declared client must be present and
    must match the bound workspace.
    """
    task_id = _required(task, "task_id", UnknownTask)
    workspace_id = _required(task, "workspace_id", WorkspaceMismatch)
    _required(batch, "batch_id", UntrustedField)
    binding = store.binding(workspace_id, task_id)
    if binding is None:
        raise UnknownTask("workspace_or_task_not_bound")
    declared = task.get("client_id")
    if not isinstance(declared, str) or not declared.strip():
        raise WorkspaceMismatch("declared_client_missing")
    if declared != store.context.client:
        raise WorkspaceMismatch("declared_client_does_not_match_workspace")

    platforms = task.get("platforms")
    if platforms is not None and not isinstance(platforms, list):
        raise UntrustedField("platforms_invalid")
    signals = []
    for driver in drivers:
        if getattr(driver, "read_only", None) is not True:
            raise DriverRefused("driver_is_not_read_only")
        if getattr(driver, "paid", False):
            raise PaidSourceRefused("paid_source_requires_explicit_opt_in")
        declared_platform = getattr(driver, "platform", None)
        if not isinstance(declared_platform, str) or not declared_platform:
            raise DriverRefused("driver_platform_missing")
        for item in driver.fetch():
            if item.platform != declared_platform:
                raise UntrustedField("driver_platform_mismatch")
            if platforms is not None and item.platform not in platforms:
                raise UnsupportedPlatform(item.platform)
            adapter = adapters.get(item.platform)
            if adapter is None:
                raise UnsupportedPlatform(str(item.platform))
            signals.append(adapter.to_signal(item))

    return store.write_batch(
        task=task,
        batch=batch,
        manifest=_manifest(task, batch, signals),
        signals=signals,
    )
