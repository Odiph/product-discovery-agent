"""The arcade loading banner shown before the overlay (approved 2026-12-06).

A borderless 520x300 window, centred and on top: `— INSERT INTERVIEW —`, the
block title with an orange drop shadow, a segmented bar, a rotating phrase
typed out under it, and a bottom strip linking to the repo (star) and its
issue form (feedback). What it shows at each moment, and when it may close,
is `SplashModel`'s decision; this file only draws it and feeds it input.

Two rules matter more than the drawing:

- A banner is never a reason not to record. Any error while drawing ends the
  banner and hands over to the overlay at once (`tick`), and the caller treats
  a banner that fails to build the same way.
- A click on a link opens it and does NOT skip the banner; resting the pointer
  on a link holds the banner, so the link stays there to be clicked.

`python -m app.overlay.splash` shows it over a bare root, for a look.
"""

from __future__ import annotations

import logging
import random
import time
import tkinter as tk
from typing import Any, Callable, Optional

from app.overlay.links import FEEDBACK_URL, REPO_URL, open_url
from app.overlay.splash_model import BAR_SEGMENTS, SplashModel
from app.overlay.window import ACCENT_COACH, ACCENT_HINT, BG, BG_BUTTON, FG, FG_DIM

logger = logging.getLogger(__name__)

WIDTH, HEIGHT = 520, 300
FRAME_PX = 3
SHADOW_PX = 3
TICK_MS = 50
CURSOR_BLINK_S = 0.5
FONT_FAMILY = "Consolas"

KICKER = "— INSERT INTERVIEW —"
TITLE_LINES = ("PRODUCT", "DISCOVERY", "AGENT")
STAR_TEXT = "★ LIKE IT? STAR US ON GITHUB"
FEEDBACK_TEXT = "✉ SEND FEEDBACK"
LINKS = {"star": REPO_URL, "feedback": FEEDBACK_URL}

# Layout, in canvas pixels.
_KICKER_Y = 32
_TITLE_TOP_Y = 66
_TITLE_LINE_PX = 30
_BAR_LEFT, _BAR_RIGHT = 78, 442          # 70% of the width, centred
_BAR_TOP, _BAR_BOTTOM = 160, 176
_BAR_PAD = 4
_SEGMENT_GAP = 3
_PHRASE_Y = 196
_STRIP_Y = 266
_STRIP_TEXT_Y = 284
_STRIP_MARGIN = 14


class Splash:
    def __init__(
        self,
        root: tk.Misc,
        *,
        model: SplashModel,
        on_done: "Callable[[], None]",
        clock: "Callable[[], float]" = time.monotonic,
        opener: "Callable[[str], object]" = open_url,
    ) -> None:
        self._root = root
        self._model = model
        self._on_done = on_done
        self._clock = clock
        self._opener = opener
        self._t0: "Optional[float]" = None
        self._ready = self._skipped = self._hovering = self._done = False
        self._job: "Optional[Any]" = None

        self.window = tk.Toplevel(root)
        self.window.overrideredirect(True)
        self.window.attributes("-topmost", True)
        self.window.configure(bg=BG)
        self._canvas = tk.Canvas(self.window, width=WIDTH, height=HEIGHT, bg=BG,
                                 highlightthickness=0, borderwidth=0)
        self._canvas.pack()
        self._segments: "list[int]" = []
        self._phrase_id = 0
        try:
            self._draw_static()
        except Exception:
            self._discard()
            raise

    # --- input ------------------------------------------------------------

    def start(self) -> None:
        """Shows the first frame and starts the frame loop. If any of that
        fails, the window goes before the error does: a banner that never
        ticks would sit frozen and on top of the overlay."""
        try:
            self._start()
        except Exception:
            self._discard()
            raise

    def _start(self) -> None:
        self._t0 = self._clock()
        self._centre()
        self._draw(0.0)
        self.window.bind("<Key>", lambda _e: self.skip())
        self._canvas.bind("<Button-1>", lambda e: self.click_at(e.x, e.y))
        self._canvas.bind("<Motion>", lambda e: self.pointer_at(e.x, e.y))
        self._canvas.bind("<Leave>", lambda _e: self.pointer_at(-1, -1))
        self.window.focus_force()
        self._job = self._root.after(TICK_MS, self._scheduled_tick)

    def mark_ready(self) -> None:
        self._ready = True

    def skip(self) -> None:
        self._skipped = True

    def click_at(self, x: float, y: float) -> None:
        link = self._link_at(x, y)
        if link is None:
            self.skip()
            return
        self._opener(LINKS[link])

    def pointer_at(self, x: float, y: float) -> None:
        link = self._link_at(x, y)
        self._hovering = link is not None
        for name in LINKS:
            self._canvas.itemconfigure(name, fill=FG if name == link else FG_DIM)

    def link_centre(self, name: str) -> "tuple[float, float]":
        x0, y0, x1, y1 = self._canvas.bbox(name)
        return (x0 + x1) / 2, (y0 + y1) / 2

    # --- the frame loop ---------------------------------------------------

    def _scheduled_tick(self) -> None:
        self._job = None
        self.tick()
        if not self._done:
            self._job = self._root.after(TICK_MS, self._scheduled_tick)

    def tick(self) -> None:
        """One frame. Closes (once) when the model says so, or at once if
        drawing fails: a broken banner must hand over, never hang."""
        if self._done:
            return
        t = self._clock() - (self._t0 if self._t0 is not None else self._clock())
        try:
            self._draw(t)
            close = self._model.should_close(t, ready=self._ready, hovering=self._hovering,
                                             skipped=self._skipped)
        except Exception as exc:  # noqa: BLE001 -- see the module docstring
            logger.warning("loading banner failed, opening the overlay error_type=%s", type(exc).__name__)
            close = True
        if close:
            self._finish()

    def _discard(self) -> None:
        self._done = True
        try:
            self.window.destroy()
        except tk.TclError:
            pass

    def _finish(self) -> None:
        self._done = True
        if self._job is not None:
            try:
                self._root.after_cancel(self._job)
            except tk.TclError:
                pass
            self._job = None
        try:
            self.window.destroy()
        except tk.TclError:
            pass
        self._on_done()

    # --- drawing ----------------------------------------------------------

    def _font(self, size: int, weight: str = "normal") -> "tuple[str, int, str]":
        return (FONT_FAMILY, size, weight)

    def _draw_static(self) -> None:
        c = self._canvas
        half = FRAME_PX / 2
        c.create_rectangle(half, half, WIDTH - half, HEIGHT - half, outline=BG_BUTTON, width=FRAME_PX)
        c.create_text(WIDTH / 2, _KICKER_Y, text=KICKER, fill=FG_DIM, font=self._font(9))
        for i, line in enumerate(TITLE_LINES):
            y = _TITLE_TOP_Y + i * _TITLE_LINE_PX
            c.create_text(WIDTH / 2 + SHADOW_PX, y + SHADOW_PX, text=line, fill=ACCENT_COACH,
                          font=self._font(22, "bold"))
            c.create_text(WIDTH / 2, y, text=line, fill=FG, font=self._font(22, "bold"))
        c.create_rectangle(_BAR_LEFT, _BAR_TOP, _BAR_RIGHT, _BAR_BOTTOM, outline=FG, width=2)
        inner_left, inner_right = _BAR_LEFT + _BAR_PAD, _BAR_RIGHT - _BAR_PAD
        width = (inner_right - inner_left + _SEGMENT_GAP) / BAR_SEGMENTS - _SEGMENT_GAP
        for i in range(BAR_SEGMENTS):
            x0 = inner_left + i * (width + _SEGMENT_GAP)
            self._segments.append(c.create_rectangle(
                x0, _BAR_TOP + _BAR_PAD, x0 + width, _BAR_BOTTOM - _BAR_PAD, fill=BG, width=0))
        self._phrase_id = c.create_text(WIDTH / 2, _PHRASE_Y, text="", fill=ACCENT_HINT, font=self._font(10))
        c.create_line(FRAME_PX, _STRIP_Y, WIDTH - FRAME_PX, _STRIP_Y, fill=BG_BUTTON, width=2)
        c.create_text(_STRIP_MARGIN, _STRIP_TEXT_Y, text=STAR_TEXT, anchor="w", fill=FG_DIM,
                      font=self._font(9), tags=("star",))
        c.create_text(WIDTH - _STRIP_MARGIN, _STRIP_TEXT_Y, text=FEEDBACK_TEXT, anchor="e", fill=FG_DIM,
                      font=self._font(9), tags=("feedback",))

    def _draw(self, t: float) -> None:
        cells = self._model.bar_cells(t, ready=self._ready)
        for i, segment in enumerate(self._segments):
            self._canvas.itemconfigure(segment, fill=ACCENT_COACH if i < cells else BG)
        cursor = "_" if int(t / CURSOR_BLINK_S) % 2 == 0 else " "
        self._canvas.itemconfigure(self._phrase_id, text=self._model.typed_at(t) + cursor)

    def _centre(self) -> None:
        x = (self.window.winfo_screenwidth() - WIDTH) // 2
        y = (self.window.winfo_screenheight() - HEIGHT) // 2
        self.window.geometry(f"{WIDTH}x{HEIGHT}+{x}+{y}")

    def _link_at(self, x: float, y: float) -> "Optional[str]":
        for name in LINKS:
            box = self._canvas.bbox(name)
            if box and box[0] <= x <= box[2] and box[1] <= y <= box[3]:
                return name
        return None


def build(root: tk.Misc, *, on_done: "Callable[[], None]") -> Splash:
    """The production banner: phrases in a fresh order for this launch."""
    return Splash(root, model=SplashModel.shuffled(random.Random()), on_done=on_done)


if __name__ == "__main__":
    demo_root = tk.Tk()
    demo_root.withdraw()
    banner = build(demo_root, on_done=demo_root.destroy)
    banner.start()
    banner.mark_ready()
    demo_root.mainloop()
