"""What the floater pill says (approved 2026-12-06, part 2 of the arcade thread).

While recording, the overlay can fold into a small pill: the record dot and timer,
the You / Them meters, then one of a problem word, the survey progress (k/n) or
the marks count (UX redesign phase 2; the coach dot is gone). This module
decides all of it from an `OverlayState`, headless, so `window.py` only draws.

The light follows a fixed priority so the worst thing wins: a stopped transcript
outranks a muted microphone, and a dead call feed outranks a device switch.
Healthy is a quiet green "OK". The pill never opens itself, even on red; the light
is the alarm.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from app.overlay.health import health_view
from app.overlay.model import STATE_STOPPING, OverlayState, format_elapsed

# Movement under this, between press and release, is a click (open the panel);
# at or over it, a drag (move the pill). Small enough that a deliberate drag is
# never read as a click, large enough that a shaky click is not read as a drag.
CLICK_PX = 4

# How close to a screen edge a dropped pill must be to be pulled flush against it.
SNAP_PX = 24


@dataclass(frozen=True)
class FloaterView:
    timer: str
    you_bars: "Optional[int]"
    them_bars: int
    tail: str
    tail_warn: bool
    problem: bool


def floater_view(state: OverlayState) -> FloaterView:
    """UX redesign phase 2: the meters, then ONE of the problem word (the
    health line's), the survey progress, or the marks count."""
    health = health_view(state)
    problem = health.tone in ("warn", "bad")
    if state.phase == STATE_STOPPING:
        tail = "stopping"
    elif problem:
        tail = health.word
    elif state.body_kind == "scripted" and state.total_count > 0:
        tail = f"{state.asked_count}/{state.total_count}"
    elif state.body_kind == "transcript" and state.marks_count:
        tail = f"\u2605{state.marks_count}"
    else:
        tail = ""
    return FloaterView(
        timer=format_elapsed(state.elapsed_s), you_bars=health.you_bars, them_bars=health.them_bars,
        tail=tail, tail_warn=problem and state.phase != STATE_STOPPING, problem=problem,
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
