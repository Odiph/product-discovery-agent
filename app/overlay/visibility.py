"""The one visibility rule: the overlay is never left where it cannot be seen.

Found live 2026-12-17: the full panel sat at x=1656, y=-254 on a single
1536x864 monitor, entirely off screen. Only the pill checked a remembered spot,
and only its top-left point. The tray's "Stop the recording and quit?" was then
asked in that invisible window, so Quit looked dead.

The rule: if the window's top strip -- the part you grab to move it -- is on a
monitor's work area by a usable margin, leave it alone (it is wherever the
operator put it, a second monitor included). Otherwise pull the whole window
into the nearest monitor. Monitors come from the OS: Tk knows only the main
screen, and a window on a second monitor must stay there (review 2026-12-06).

Pure functions plus one OS query, so every case is tested without a display.
"""

from __future__ import annotations

import logging
import re
from typing import Any, Callable, Optional, Sequence, Tuple

logger = logging.getLogger(__name__)

# (left, top, right, bottom) in virtual-screen pixels, right/bottom exclusive.
Rect = Tuple[int, int, int, int]

# The top strip of the window: where the drag starts.
GRAB_STRIP_PX = 24
# How much of that strip must be on one monitor to still be grabbed.
MIN_GRAB_PX = 80
MIN_GRAB_HEIGHT_PX = GRAB_STRIP_PX // 2

_POSITION = re.compile(r"^\d+x\d+\+(-?\d+)\+(-?\d+)$")


def _overlap(a: Rect, b: Rect) -> "tuple[int, int]":
    width = min(a[2], b[2]) - max(a[0], b[0])
    height = min(a[3], b[3]) - max(a[1], b[1])
    return max(0, width), max(0, height)


def _grabbable(x: int, y: int, w: int, h: int, monitors: "Sequence[Rect]") -> bool:
    strip = (x, y, x + w, y + min(GRAB_STRIP_PX, h))
    need_w, need_h = min(MIN_GRAB_PX, w), min(MIN_GRAB_HEIGHT_PX, h)
    for monitor in monitors:
        width, height = _overlap(strip, monitor)
        if width >= need_w and height >= need_h:
            return True
    return False


def _nearest(x: int, y: int, w: int, h: int, monitors: "Sequence[Rect]") -> Rect:
    window = (x, y, x + w, y + h)

    def _area(monitor: Rect) -> int:
        width, height = _overlap(window, monitor)
        return width * height

    best = max(monitors, key=_area)
    if _area(best) > 0:
        return best
    cx, cy = x + w / 2, y + h / 2

    def _distance(monitor: Rect) -> float:
        mx, my = (monitor[0] + monitor[2]) / 2, (monitor[1] + monitor[3]) / 2
        return (cx - mx) ** 2 + (cy - my) ** 2

    return min(monitors, key=_distance)


def _clamp(value: int, size: int, low: int, high: int) -> int:
    """Into [low, high - size]; a window larger than the span pins to `low`."""
    if size >= high - low:
        return low
    return min(max(value, low), high - size)


def keep_visible(x: int, y: int, w: int, h: int, monitors: "Sequence[Rect]") -> "tuple[int, int]":
    """Where a w x h window at (x, y) should be. Unchanged while its top strip
    can be grabbed on some monitor; otherwise clamped whole into the monitor
    holding most of it, or, holding none of it, the one nearest its centre.
    With no monitors known, unchanged: nothing to measure against."""
    if not monitors or _grabbable(x, y, w, h, monitors):
        return x, y
    monitor = _nearest(x, y, w, h, monitors)
    return _clamp(x, w, monitor[0], monitor[2]), _clamp(y, h, monitor[1], monitor[3])


def parse_position(geometry: str) -> "Optional[tuple[int, int]]":
    """(x, y) from Tk's "WxH+X+Y", negatives included ("+-900+300"). None for
    anything else, including Tk's right/bottom-relative "-X" form."""
    match = _POSITION.match(geometry or "")
    if match is None:
        return None
    return int(match.group(1)), int(match.group(2))


def monitor_work_areas() -> "Optional[tuple[Rect, ...]]":
    """Every connected monitor's work area (taskbar excluded), from the OS.
    None when not on Windows or if asking fails: callers then use Tk's main
    screen."""
    try:
        import ctypes
        from ctypes import wintypes

        class _MonitorInfo(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                        ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]

        user32 = ctypes.windll.user32
        found: "list[Rect]" = []
        proc_type = ctypes.WINFUNCTYPE(ctypes.c_int, wintypes.HMONITOR, wintypes.HDC,
                                       ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)

        def _collect(monitor, _hdc, _rect, _data) -> int:
            info = _MonitorInfo()
            info.cbSize = ctypes.sizeof(_MonitorInfo)
            if user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
                work = info.rcWork
                found.append((work.left, work.top, work.right, work.bottom))
            return 1

        if not user32.EnumDisplayMonitors(None, None, proc_type(_collect), 0):
            return None
        return tuple(found) or None
    except Exception as exc:  # noqa: BLE001 -- not Windows, or no user32: fall back to Tk
        logger.debug("monitor list unavailable error_type=%s", type(exc).__name__)
        return None


def bring_on_screen(root: Any, monitor_areas: "Callable[[], Optional[Sequence[Rect]]]") -> bool:
    """Applies `keep_visible` to a Tk window, moving it only when it must.
    True when it moved. The OS monitor list, else Tk's main screen; a failing
    query is the same as an unknown one."""
    root.update_idletasks()
    at = parse_position(root.geometry())
    if at is None:
        return False
    try:
        monitors = monitor_areas()
    except Exception as exc:  # noqa: BLE001 -- a convenience query must never stop the overlay
        logger.warning("monitor list failed error_type=%s", type(exc).__name__)
        monitors = None
    if not monitors:
        monitors = ((0, 0, root.winfo_screenwidth(), root.winfo_screenheight()),)
    width, height = root.winfo_reqwidth(), root.winfo_reqheight()
    x, y = keep_visible(at[0], at[1], width, height, monitors)
    if (x, y) == at:
        return False
    logger.info("overlay was off screen; moved back onto a monitor")
    root.geometry(f"+{x}+{y}")
    return True
