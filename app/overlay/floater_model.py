"""What the floater pill says (approved 2026-12-06, part 2 of the arcade thread).

While recording, the overlay can fold into a small pill: the record dot and timer,
ONE health light with a word, the survey coverage, and the coach dot. This module
decides all of it from an `OverlayState`, headless, so `window.py` only draws.

The light follows a fixed priority so the worst thing wins: a stopped transcript
outranks a muted microphone, and a dead call feed outranks a device switch.
Healthy is a quiet green "OK". The pill never opens itself, even on red; the light
is the alarm.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from app.overlay.model import STATE_STOPPING, OverlayState, format_elapsed
from app.web.status import (
    FAILED_SIDE_COACH,
    REASON_LAGGING,
    STATUS_DEGRADED,
    STATUS_FAILED,
)

HEALTH_OK = "ok"
HEALTH_WARN = "warn"
HEALTH_BAD = "bad"
HEALTH_IDLE = "idle"

# Movement under this, between press and release, is a click (open the panel);
# at or over it, a drag (move the pill). Small enough that a deliberate drag is
# never read as a click, large enough that a shaky click is not read as a drag.
CLICK_PX = 4
# How close to a screen edge a dropped pill must be to be pulled flush against it.
SNAP_PX = 24
# How long the coach dot blinks after a new suggestion arrives.
COACH_BLINK_S = 6.0

_SIDE_WORD = {"interviewer": "MIC?", "interviewee": "CALL?", "mic": "MIC?", "call": "CALL?"}


@dataclass(frozen=True)
class FloaterView:
    timer: str
    health: str
    word: str
    coverage: "Optional[tuple[int, int]]"
    coach_lit: bool


def _health(state: OverlayState) -> "tuple[str, str]":
    if state.phase == STATE_STOPPING:
        return HEALTH_IDLE, "STOPPING"
    if state.status == STATUS_FAILED and state.status_side != FAILED_SIDE_COACH:
        return HEALTH_BAD, "STOPPED"
    if state.status == STATUS_DEGRADED:
        if state.status_reason == REASON_LAGGING:
            return HEALTH_WARN, "LAG"
        return HEALTH_WARN, _SIDE_WORD.get(state.status_side or "", "CALL?")
    for side in ("call", "mic"):
        if side in state.device_warnings:
            return HEALTH_WARN, _SIDE_WORD[side]
    if state.status == STATUS_FAILED:
        return HEALTH_WARN, "COACH?"
    if state.device_notices:
        return HEALTH_WARN, "SWITCHED"
    if not state.mic_on:
        return HEALTH_IDLE, "MIC OFF"
    return HEALTH_OK, "OK"


def floater_view(state: OverlayState) -> FloaterView:
    health, word = _health(state)
    has_survey = state.shows_coaching and state.shows_question_panel and state.total_count > 0
    return FloaterView(
        timer=format_elapsed(state.elapsed_s),
        health=health,
        word=word,
        coverage=(state.asked_count, state.total_count) if has_survey else None,
        coach_lit=state.shows_coaching and state.coach_mode == "on" and state.has_coach_line,
    )


def is_click(dx: float, dy: float) -> bool:
    return abs(dx) < CLICK_PX and abs(dy) < CLICK_PX


def snap(x: int, y: int, width: int, height: int, screen_w: int, screen_h: int,
         margin: int = SNAP_PX) -> "tuple[int, int]":
    """Where a pill dropped at (x, y) settles: flush against a main-screen edge
    it was dropped within `margin` of (either side of it), otherwise exactly
    where it was dropped. Never clamped: Tk knows only the main screen, and a
    pill on a second monitor must stay there (review, 2026-12-06)."""
    max_x, max_y = max(0, screen_w - width), max(0, screen_h - height)
    return _settle(x, max_x, margin), _settle(y, max_y, margin)


def _settle(value: int, high: int, margin: int) -> int:
    if abs(value) < margin:
        return 0
    if abs(value - high) < margin:
        return high
    return value


def on_a_monitor(x: int, y: int) -> bool:
    """Whether (x, y) is on any connected monitor, so a spot remembered on a
    monitor unplugged since is not reused. Windows asks the OS; anywhere else,
    or if that fails, it answers yes and the spot is trusted."""
    try:
        import ctypes
        from ctypes import wintypes

        monitor_defaulttonull = 0
        point = wintypes.POINT(int(x), int(y))
        return bool(ctypes.windll.user32.MonitorFromPoint(point, monitor_defaulttonull))
    except Exception:  # noqa: BLE001 -- not Windows, or no user32: trust the spot
        return True
