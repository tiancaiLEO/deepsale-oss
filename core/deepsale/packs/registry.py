"""Workspace-scoped pack loading, with no global current industry and no fallback.

A :class:`PackRegistry` reads packs from one workspace's ``packs/`` directory.
Each pack is stored as ``packs/<name>/<version>.json``.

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
import re
from pathlib import Path

from .base import IndustryPack, InvalidPack, PackNotFound
from ..workspace import WorkspaceContext, UnsafePath

# A pack identifier is one portable path segment: no separators, no traversal,
# no leading dot, no trailing dot/space (Windows would trim it), no control
# characters and no pipe (the workspace separator).
_PACK_ID = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?$")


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

    def __init__(self, context: WorkspaceContext) -> None:
        self.context = context
        self.packs_dir = context.base_dir / "packs"

    def pack_path(self, name: str, version: str) -> Path:
        return self.packs_dir / name / ("%s.json" % version)

    def load(self, name: str, version: str, *, hard_rule=None) -> IndustryPack:
        # Identity first: nothing below this line runs for a bad identifier, so
        # an out-of-bounds name cannot probe any file system at all.
        name = _validated("name", name)
        version = _validated("version", version)
        path = self.pack_path(name, version)
        try:
            owned = self.context.require_owned(path)
        except UnsafePath:
            raise InvalidPack("pack_outside_workspace: %s@%s" % (name, version)) from None
        if not owned.exists():
            raise PackNotFound("pack_not_found: %s@%s" % (name, version))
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
