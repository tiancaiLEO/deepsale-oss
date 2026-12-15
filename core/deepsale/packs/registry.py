"""Workspace-scoped pack loading, with no global current industry and no fallback.

A :class:`PackRegistry` reads packs from one workspace's ``packs/`` directory.
Each pack is stored as ``packs/<name>/<version>.json`` or ``packs/<name>/pack.json``.
A read-only ``builtin_packs_dir`` may be supplied as a lower-priority fallback;
a workspace pack always wins over a builtin pack. Workspace-level feedback
overrides live in ``config/feedback_overrides/<name>.json`` and are applied to a
new immutable instance, so builtin packs are never mutated on disk.

The name and version are validated as strict, portable identifiers *before* any
path is built or probed. A pack name is caller data, and a traversal segment would
turn ``load`` into an existence oracle across client workspaces: ``exists()``
would answer for another tenant's tree. So a bad name is refused as
:class:`InvalidPack` without a single ``exists``/``stat`` call, and ownership is
re-checked before the file is read. A missing, malformed or invalid pack raises a
typed error for that call only; it never selects another industry and never
affects a different task or client running in the same process.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

from .base import IndustryPack, InvalidPack, PackNotFound
from ..workspace import WorkspaceContext, UnsafePath

# A pack identifier is one portable path segment: no separators, no traversal,
# no leading dot, no trailing dot/space (Windows would trim it), no control
# characters and no pipe (the workspace separator).
_PACK_ID = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?$")
REPO_PACKS_DIR = Path(__file__).resolve().parents[3] / "packs"


def _validated(kind: str, value) -> str:
    if not isinstance(value, str):
        raise InvalidPack("invalid_pack_%s" % kind)
    if not _PACK_ID.match(value):
        raise InvalidPack("invalid_pack_%s" % kind)
    if ".." in value or "|" in value:
        raise InvalidPack("invalid_pack_%s" % kind)
    return value


class PackRegistry:
    """Load ``name@version`` packs from exactly one workspace directory."""

    def __init__(
        self,
        context: WorkspaceContext,
        builtin_packs_dir: Path | None = None,
    ) -> None:
        self.context = context
        self.packs_dir = context.base_dir / "packs"
        self.builtin_packs_dir = (
            Path(builtin_packs_dir) if builtin_packs_dir is not None else None
        )

    def pack_path(self, name: str, version: str) -> Path:
        return self.packs_dir / name / ("%s.json" % version)

    def _workspace_pack_json_path(self, name: str) -> Path:
        return self.packs_dir / name / "pack.json"

    def _feedback_override_path(self, name: str) -> Path:
        return self.context.base_dir / "config" / "feedback_overrides" / ("%s.json" % name)

    def _load_document(
        self,
        *,
        owned: Path,
        name: str,
        version: str,
        hard_rule,
        allow_version_mismatch_as_missing: bool,
    ) -> IndustryPack | None:
        try:
            payload = json.loads(owned.read_text(encoding="utf-8"))
        except (ValueError, UnicodeDecodeError):
            raise InvalidPack("pack_unreadable: %s@%s" % (name, version)) from None
        if not isinstance(payload, dict):
            raise InvalidPack("pack_must_be_an_object")
        if allow_version_mismatch_as_missing:
            declared_version = payload.get("version")
            if declared_version != version:
                return None
        pack = IndustryPack.from_dict(payload, hard_rule=hard_rule)
        if pack.name != name or pack.version != version:
            raise InvalidPack("pack_identity_mismatch: %s@%s" % (name, version))
        return pack

    def _load_builtin(
        self,
        *,
        name: str,
        version: str,
        hard_rule,
    ) -> IndustryPack | None:
        base = self.builtin_packs_dir
        if base is None:
            return None
        base_real = Path(base).resolve()
        candidates = (
            (base / name / ("%s.json" % version), False),
            (base / name / "pack.json", True),
        )
        for candidate, allow_version_mismatch_as_missing in candidates:
            try:
                resolved = candidate.resolve()
            except OSError:
                raise InvalidPack("pack_outside_builtin: %s@%s" % (name, version)) from None
            if not resolved.is_relative_to(base_real):
                raise InvalidPack("pack_outside_builtin: %s@%s" % (name, version))
            if not resolved.is_file():
                continue
            pack = self._load_document(
                owned=resolved,
                name=name,
                version=version,
                hard_rule=hard_rule,
                allow_version_mismatch_as_missing=allow_version_mismatch_as_missing,
            )
            if pack is not None:
                return pack
        return None

    def _apply_feedback_override(self, pack: IndustryPack, name: str) -> IndustryPack:
        path = self._feedback_override_path(name)
        try:
            owned = self.context.require_owned(path)
        except UnsafePath:
            raise InvalidPack("feedback_override_outside_workspace: %s" % name) from None
        if not owned.exists():
            return pack
        try:
            payload = json.loads(owned.read_text(encoding="utf-8"))
        except (ValueError, UnicodeDecodeError):
            raise InvalidPack("feedback_override_unreadable: %s" % name) from None
        if not isinstance(payload, dict):
            raise InvalidPack("feedback_override_must_be_an_object")
        feedback_exclude = payload.get("feedback_exclude", ())
        feedback_hints = payload.get("feedback_hints", ())
        if not isinstance(feedback_exclude, (list, tuple)):
            raise InvalidPack("feedback_override_exclude_invalid: %s" % name)
        if not isinstance(feedback_hints, (list, tuple)):
            raise InvalidPack("feedback_override_hints_invalid: %s" % name)
        raw_preferences = payload.get("client_preferences")
        if raw_preferences is not None:
            from ..feedback_profile import (
                FeedbackCalibrationError,
                _compile_client_preference_hints,
                _is_compiled_onboarding_hint,
                _preferences_from_mapping,
            )

            try:
                preferences = _preferences_from_mapping(raw_preferences)
            except FeedbackCalibrationError:
                raise InvalidPack(
                    "feedback_override_preferences_invalid: %s" % name
                ) from None
            compiled = _compile_client_preference_hints(preferences)
            if compiled and any(hint not in feedback_hints for hint in compiled):
                preserved = [
                    hint
                    for hint in feedback_hints
                    if not _is_compiled_onboarding_hint(hint)
                ]
                feedback_hints = [*compiled, *preserved][:8]
        return pack.with_feedback_overrides(
            feedback_exclude=feedback_exclude,
            feedback_hints=feedback_hints,
        )

    def load(self, name: str, version: str, *, hard_rule=None) -> IndustryPack:
        # Identity first: nothing below this line runs for a bad identifier, so
        # an out-of-bounds name cannot probe any file system at all.
        name = _validated("name", name)
        version = _validated("version", version)

        pack: IndustryPack | None = None
        path = self.pack_path(name, version)
        try:
            owned = self.context.require_owned(path)
        except UnsafePath:
            raise InvalidPack("pack_outside_workspace: %s@%s" % (name, version)) from None
        if owned.exists():
            pack = self._load_document(
                owned=owned,
                name=name,
                version=version,
                hard_rule=hard_rule,
                allow_version_mismatch_as_missing=False,
            )
        else:
            fallback = self._workspace_pack_json_path(name)
            try:
                owned_fallback = self.context.require_owned(fallback)
            except UnsafePath:
                raise InvalidPack("pack_outside_workspace: %s@%s" % (name, version)) from None
            if owned_fallback.exists():
                pack = self._load_document(
                    owned=owned_fallback,
                    name=name,
                    version=version,
                    hard_rule=hard_rule,
                    allow_version_mismatch_as_missing=True,
                )

        if pack is None and self.builtin_packs_dir is not None:
            pack = self._load_builtin(name=name, version=version, hard_rule=hard_rule)

        if pack is None:
            raise PackNotFound("pack_not_found: %s@%s" % (name, version))

        return self._apply_feedback_override(pack, name)


def _is_template_name(name: str) -> bool:
    folded = str(name).casefold()
    return folded.startswith("_") or folded == "template" or folded.startswith("template_") or folded.startswith("template-")


def _iter_directory_packs(root: Path, *, context: WorkspaceContext | None):
    """Yield validated packs under ``root/<folder>/*.json`` without following links."""
    if root is None:
        return
    try:
        real_root = Path(os.path.realpath(root))
    except OSError:
        return
    if not real_root.is_dir():
        return
    try:
        folders = sorted(real_root.iterdir(), key=lambda entry: entry.name)
    except OSError:
        return
    for folder in folders:
        folder_name = folder.name
        if _is_template_name(folder_name):
            continue
        if folder.is_symlink() or not folder.is_dir():
            continue
        try:
            candidates = sorted(folder.glob("*.json"), key=lambda entry: entry.name)
        except OSError:
            continue
        for candidate in candidates:
            try:
                if context is not None:
                    path = context.require_owned(candidate)
                else:
                    resolved = Path(os.path.realpath(candidate))
                    if not resolved.is_relative_to(real_root):
                        continue
                    path = resolved
                if not path.is_file():
                    continue
                payload = json.loads(path.read_text(encoding="utf-8"))
                if not isinstance(payload, dict):
                    continue
                pack = IndustryPack.from_dict(payload)
            except Exception:
                continue
            if pack.name != folder_name or _is_template_name(pack.name):
                continue
            if candidate.name != "pack.json" and pack.version != candidate.stem:
                continue
            yield pack


def discover_packs(
    context: WorkspaceContext,
    builtin_packs_dir: Path | None = None,
    *,
    exclude_names=(),
) -> list[dict]:
    """List builtin and workspace packs grouped by ``name@version``.

    Workspace definitions win over a builtin definition of the same identity.
    Template folders (``_*`` or ``template*``) are excluded, as are any names
    explicitly excluded by the caller. Nothing here reads a default industry or
    falls back when the list is empty.
    """
    excluded = {str(name) for name in exclude_names if isinstance(name, str) and name}
    found: dict[tuple[str, str], dict] = {}
    sources = (
        (builtin_packs_dir, "builtin", None),
        (context.base_dir / "packs", "workspace", context),
    )
    for root, source, owner in sources:
        if root is None:
            continue
        for pack in _iter_directory_packs(Path(root), context=owner):
            if pack.name in excluded or _is_template_name(pack.name):
                continue
            found[(pack.name, pack.version)] = {
                "name": pack.name,
                "version": pack.version,
                "display_name": pack.display_name or pack.name,
                "source": source,
                "status": "active",
                "service_categories": sorted(pack.service_taxonomy.keys()),
                "hard_rule_count": len(pack.hard_rules),
                "soft_preference_count": len(pack.soft_preferences),
                "boundary_example_count": len(pack.boundary_examples),
                "rules_fingerprint": pack.rules_fingerprint,
            }
    return [found[key] for key in sorted(found)]
