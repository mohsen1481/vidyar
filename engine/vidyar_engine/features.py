"""Feature flags for a future free/pro split.

Everything is free in the open-source build. Paid features can later be provided by a separate,
closed module or online service that registers itself here (`register_provider`). Keeping the
check in one place means the open-source core never contains licence-cracking targets.
"""
from __future__ import annotations

FREE = {"auto_cut", "sync", "subtitles_local", "subtitles_api", "reels", "ai_edit", "style_reference", "nle_export",
        "youtube_meta", "brand_kit", "queue", "audio_enhance"}

_provider = None


def register_provider(provider) -> None:
    """provider must implement .enabled(feature) -> bool and .info() -> dict"""
    global _provider
    _provider = provider


def enabled(feature: str) -> bool:
    if feature in FREE:
        return True
    return bool(_provider and _provider.enabled(feature))


def info() -> dict:
    return {"edition": "community", "free": sorted(FREE), "pro": (_provider.info() if _provider else {})}
