"""Industry packs: immutable, workspace-scoped rule definitions.

A pack is loaded explicitly by ``name@version`` from the owning workspace. The
core never keeps a process-global "current industry", never switches packs
through the environment, and never falls back to another industry when a pack
is missing or invalid.
"""

from .base import (
    DeclarativeRule,
    IndustryPack,
    InvalidPack,
    PackError,
    PackNotFound,
    SoftPreference,
)
from .registry import PackRegistry

__all__ = [
    "DeclarativeRule",
    "IndustryPack",
    "PackRegistry",
    "PackError",
    "PackNotFound",
    "InvalidPack",
    "SoftPreference",
]
