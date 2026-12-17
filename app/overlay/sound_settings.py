"""Opens the system's sound settings: the "pick call audio ›" / "pick
microphone ›" fix on a problem card (UX redesign phase 2). The overlay has no
device chooser of its own, so the fix is where the user picks devices anyway.

Windows and macOS only; anywhere else `supported()` is False and the panel
offers no such link.
"""
from __future__ import annotations

import logging
import os
import subprocess
import sys
from typing import Callable, Optional

logger = logging.getLogger(__name__)

WINDOWS_URI = "ms-settings:sound"
MACOS_URI = "x-apple.systempreferences:com.apple.preference.sound"


def supported(platform: Optional[str] = None) -> bool:
    platform = sys.platform if platform is None else platform
    return platform == "win32" or platform == "darwin"


def _default_opener(uri: str) -> None:
    if sys.platform == "win32":
        os.startfile(uri)  # type: ignore[attr-defined]  # noqa: S606 -- a fixed settings URI
    else:
        subprocess.Popen(["open", uri])  # noqa: S603, S607 -- a fixed settings URI


def open_settings(*, platform: Optional[str] = None,
                  opener: "Optional[Callable[[str], None]]" = None) -> bool:
    """Opens the sound settings; returns whether it tried. A failure is logged,
    never raised: this runs from a click during a live call."""
    platform = sys.platform if platform is None else platform
    if not supported(platform):
        return False
    uri = WINDOWS_URI if platform == "win32" else MACOS_URI
    try:
        (opener or _default_opener)(uri)
    except Exception as exc:  # noqa: BLE001 -- a click must never take the overlay down
        logger.warning("opening the sound settings failed error_type=%s", type(exc).__name__)
        return False
    return True
