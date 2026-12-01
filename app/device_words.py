"""The words for what the device follower does, shared by the overlay's panel
(`app/overlay/model.py`) and the rendered transcript (`app/session/render.py`)
so the two never drift apart. No tkinter, no capture imports: the reason keys
are the engine's (`app/capture/follow.py`, `device_follower.py`), and
`test_overlay_device_notice` pins them to those constants.

Every text that names a device has two forms: a long one (with the "why") for
a side that has the panel's notice to itself, and a short one for when both
sides have something to say and each gets a single line."""

from __future__ import annotations

from typing import Any

DEVICE_NOTICE_VISIBLE_S = 10.0
DEVICE_SIDE_LABELS = {"mic": "MIC", "call": "CALL"}
DEVICE_WHY = {
    "windows-default": "Windows default changed",
    "call-moved": "the call moved here",
    "device-removed": "the last one disconnected",
    "stalled": "it stopped sending sound, re-opened",
    "reload": "new device",
    "reopened": "re-opened after it stopped",
    "clash-kept": "{clash_with}'s own mic would cut its sound",
}
DEVICE_FAILED_WHY = {
    "not-found": "not visible yet",
    "ambiguous": "two devices share that name",
    "no-target": "no suitable device",
    "reload-timeout": "the device change got stuck",
}
DEVICE_FAILED_OTHER_WHY = "it would not open"
DEVICE_SWITCH_TEXT = "{side} -> {device} ({why})"
DEVICE_SWITCH_NO_WHY_TEXT = "{side} -> {device}"
DEVICE_LISTENING_SUFFIX = " - listening..."
DEVICE_HEARING_SUFFIX = " - hearing"
DEVICE_CLASH_STAY_TEXT = "{side} stays on {device} ({why})"
DEVICE_CLASH_STAY_SHORT_TEXT = "{side} stays on {device}"
DEVICE_WARNING_TEXTS = {
    "stalled": "{side}: {device} stopped sending sound",
    "no-signal": "{side}: no signal from {device}",
    "muted": "{side}: {device} is muted in Windows",
    "dead": "{side}: {device} stopped recording",
}
DEVICE_FAILED_TEXT = "{side}: couldn't switch to {failed} ({why})"
DEVICE_FAILED_SHORT_TEXT = "{side}: couldn't switch to {failed}"
DEVICE_WARNING_RESET_TEXT = "warning reset by re-opening {device}"
DEVICE_UNAVAILABLE_TEXT = "Device watching unavailable: devices will not follow Windows"
DEVICE_UNAVAILABLE_SHORT_TEXT = "Devices will not follow Windows"
DEVICE_SPEAK_TEXT = "MIC: say something to check {device}"
DEVICE_SPEAK_AFTER_S = 10.0
DEVICE_NOTE_TEXTS = {
    "narrowband": "MIC: headset call mode (lower quality)",
    "quiet": "MIC: {device} is very quiet",
}
DEVICE_NO_DEVICE = "no device"
ELLIPSIS = "…"

# Names are cut harder when both sides share the area (a line each).
DEVICE_NAME_MAX_CHARS = 26
DEVICE_SHORT_NAME_MAX_CHARS = 14

# The panel's notice area is two lines of this wrap width (pixels) -- narrower
# than the panel's inside, because a wider wrap would widen the panel. Both
# character caps follow from it in one place: a line holds about this many
# bold 8 pt characters (measured 2026-11-30: a 42-character line fit in a
# 330 px label), a lone side may use two lines minus the room a wrap wastes
# at a word break.
DEVICE_WRAP_PX = 330
DEVICE_CHARS_PER_LINE = 42
DEVICE_LINE_MAX_CHARS = 2 * DEVICE_CHARS_PER_LINE  # one side, two lines


def shorten(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: max(limit - 1, 1)].rstrip() + ELLIPSIS


def why_words(reason: Any, clash_with: Any) -> str:
    """The plain reason for a switch, or "" for none the engine words."""
    template = DEVICE_WHY.get(str(reason)) if reason else None
    if template is None:
        return ""
    name = shorten(str(clash_with or ""), DEVICE_NAME_MAX_CHARS) or "the headset"
    return template.format(clash_with=name)


def failed_why_words(reason: Any) -> str:
    return DEVICE_FAILED_WHY.get(str(reason), DEVICE_FAILED_OTHER_WHY)
