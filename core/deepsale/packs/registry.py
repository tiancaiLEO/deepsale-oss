"""Workspace-scoped pack loading, with no global current industry and no fallback.

A :class:`PackRegistry` reads packs from one workspace's ``packs/`` directory.
Each pack is stored as ``packs/<name>/<version>.json``. A missing, malformed or
invalid pack raises a typed error for that call only; it never selects another
industry and never affects a different task or client running in the same
process.
"""

from __future__ import annotations

import json
from pathlib import Path

from .base import IndustryPack, InvalidPack, PackNotFound
from ..workspace import WorkspaceContext, UnsafePath


class PackRegistry:
    """Load ``name@version`` packs from exactly one workspace directory."""

    def __init__(self, context: WorkspaceContext) -> None:
        self.context = context
        self.packs_dir = context.base_dir / "packs"

    def pack_path(self, name: str, version: str) -> Path:
        return self.packs_dir / name / ("%s.json" % version)

    def load(self, name: str, version: str, *, hard_rule=None) -> IndustryPack:
        if not isinstance(name, str) or not name.strip() or "|" in name:
            raise InvalidPack("invalid_pack_name")
        if not isinstance(version, str) or not version.strip() or "|" in version:
            raise InvalidPack("invalid_pack_version")
        path = self.pack_path(name, version)
        if not path.exists():
            raise PackNotFound("pack_not_found: %s@%s" % (name, version))
        try:
            owned = self.context.require_owned(path)
        except UnsafePath:
            raise InvalidPack("pack_outside_workspace: %s@%s" % (name, version)) from None
        try:
            payload = json.loads(owned.read_text(encoding="utf-8"))
        except (ValueError, UnicodeDecodeError):
            raise InvalidPack("pack_unreadable: %s@%s" % (name, version)) from None
        if not isinstance(payload, dict):
            raise InvalidPack("pack_must_be_an_object")
        pack = IndustryPack.from_dict(payload, hard_rule=hard_rule)
        if pack.name != name or pack.version != version:
            raise InvalidPack("pack_identity_mismatch: %s@%s" % (name, version))
        return pack
