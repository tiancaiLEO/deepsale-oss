"""Data-driven platform capability descriptions.

Card copy, card rendering and delivery sinks never hard-code a platform name.
They resolve the platform carried by a lead signal through this small registry,
which also provides a safe generic fallback for any platform added later.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class PlatformCapability:
    platform: str
    display_name: str
    first_touch_label: str
    supports_comment: bool
    comment_label: str | None
    source_link_label: str


_REGISTRY: dict[str, PlatformCapability] = {}


def _register(capability: PlatformCapability, *aliases: str) -> None:
    _REGISTRY[capability.platform] = capability
    for alias in aliases:
        _REGISTRY[alias] = capability


_register(
    PlatformCapability(
        platform="xiaohongshu",
        display_name="小红书",
        first_touch_label="私信",
        supports_comment=True,
        comment_label="评论",
        source_link_label="打开小红书原文",
    )
)
_register(
    PlatformCapability(
        platform="boss",
        display_name="BOSS直聘",
        first_touch_label="首触达话术",
        supports_comment=False,
        comment_label=None,
        source_link_label="打开BOSS直聘原文",
    ),
    "boss_zhipin",
)
_register(
    PlatformCapability(
        platform="zhihu",
        display_name="知乎",
        first_touch_label="私信",
        supports_comment=True,
        comment_label="评论",
        source_link_label="打开知乎原文",
    )
)


def resolve_platform(platform: str | None) -> PlatformCapability:
    """Resolve a platform id (or alias) with a safe generic fallback."""
    raw = platform.strip() if isinstance(platform, str) else ""
    if raw:
        found = _REGISTRY.get(raw) or _REGISTRY.get(raw.casefold())
        if found is not None:
            return found
    display_name = raw or "未知平台"
    return PlatformCapability(
        platform=raw,
        display_name=display_name,
        first_touch_label="首触达话术",
        supports_comment=False,
        comment_label=None,
        source_link_label="打开%s原文" % display_name,
    )


def registered_platforms() -> dict[str, PlatformCapability]:
    """Read-only snapshot of canonical registered capabilities."""
    return {
        capability.platform: capability
        for capability in {
            id(capability): capability for capability in _REGISTRY.values()
        }.values()
    }


__all__ = ["PlatformCapability", "resolve_platform", "registered_platforms"]
