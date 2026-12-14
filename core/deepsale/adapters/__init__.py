"""Platform adapters: turn a generic raw item into a generic LeadSignal.

The core never names a platform. Adapters are looked up by the platform string a
driver reports, and each adapter only interprets its own fields. The neutral
``GenericAdapter`` lives beside the shared signal model so the transport and the
sample input can normalize a plain feed without importing a platform module.
"""

from __future__ import annotations

from ..generic import GenericAdapter, PlatformAdapter

__all__ = ["GenericAdapter", "PlatformAdapter"]
