"""Hold to start and hold to stop, drawn and bound (UX redesign phase 1).

The timing rule is `hold.py`; this is the Tk side, mixed into
`OverlayWindow`, which supplies `root`, `_clock`, `render`, `_show_hint` and
the `_hold*` fields set in its `__init__`. Kept apart so `window.py` stays
readable.
"""

from __future__ import annotations

import tkinter as tk
from typing import Any, Callable, Sequence

from app.overlay.theme import ACCENT, BG_BUTTON, BG_PANEL, FG, HOLD_HINT_BEFORE_S, HOLD_TICK_MS


class HoldControls:
    def _hold_control(self, parent: Any, text: str, font: Any, *, big: bool) -> "tuple[Any, list, Any]":
        """A held control: its words over a thin track that fills while it is
        held. Returns the outer frame, every part to arm, and the fill."""
        bg = BG_BUTTON if big else BG_PANEL
        outer = tk.Frame(parent, bg=bg, takefocus=1)
        label = tk.Label(outer, text=text, font=font, fg=FG, bg=bg,
                         padx=8, pady=8 if big else 2, cursor="hand2")
        label.pack(fill="x")
        track = tk.Frame(outer, bg=bg, height=3 if big else 2)
        track.pack(fill="x")
        fill = tk.Frame(track, bg=ACCENT)
        return outer, [outer, label, track], fill

    def _arm_hold(self, key: str, widgets: "Sequence[Any]", action: "Callable[[], None]", hint: str,
                  fill: Any) -> None:
        """Binds a control so it fires only when held for `hold.HOLD_S`
        (UX redesign phase 1, replacing Ctrl+click).

        Press (pointer or Enter) starts the hold; the bar fills; the action
        fires once when it is full. Releasing, the pointer leaving the
        control, or the window losing focus lets go and empties the bar; a
        release that was really a click says "hold". Ctrl+click still fires
        at once, silently, for anyone with the old habit."""
        self._hold_fills[key] = fill
        if self._hold_key == key:
            self._draw_fill(key)

        def press(_event: Any = None) -> str:
            self._hold_press(key, action, hint)
            return "break"

        def release(_event: Any = None) -> str:
            self._hold_release(hint=True)
            return "break"

        def leave(event: Any = None) -> None:
            under = self.root.winfo_containing(event.x_root, event.y_root) if event is not None else None
            if under is None or under not in widgets:
                self._hold_release(hint=False)

        def immediate(_event: Any = None) -> str:
            action()
            return "break"

        for widget in widgets:
            widget.bind("<ButtonPress-1>", press)
            widget.bind("<ButtonRelease-1>", release)
            widget.bind("<B1-Motion>", lambda _e: "break")
            widget.bind("<Leave>", leave)
            widget.bind("<Control-Button-1>", immediate)
            widget.bind("<KeyPress-Return>", press)
            widget.bind("<KeyRelease-Return>", release)

    def _hold_press(self, key: str, action: "Callable[[], None]", hint: str) -> None:
        # A second press while held is Enter's autorepeat: it must not restart
        # the hold, or holding Enter would never complete.
        if self._hold_key is not None:
            return
        self._hold = self._hold.pressed(self._clock())
        self._hold_key, self._hold_action, self._hold_hint = key, action, hint
        self._schedule_hold_tick()

    def _schedule_hold_tick(self) -> None:
        after = getattr(self.root, "after", None)
        if callable(after):
            self._hold_job = after(HOLD_TICK_MS, self._hold_tick)

    def _hold_tick(self) -> None:
        self._hold_job = None
        key = self._hold_key
        if key is None:
            return
        now = self._clock()
        self._draw_fill(key)
        if not self._hold.complete(now):
            self._schedule_hold_tick()
            return
        action = self._hold_action
        self._end_hold()
        if action is not None:
            action()

    def _hold_release(self, *, hint: bool) -> None:
        if self._hold_key is None:
            return
        early = self._clock() - (self._hold.started_at or 0.0) < HOLD_HINT_BEFORE_S
        text = self._hold_hint
        self._end_hold()
        if hint and early and text:
            self._show_hint(text)

    def _end_hold(self) -> None:
        key = self._hold_key
        self._hold = self._hold.released()
        self._hold_key = self._hold_action = self._hold_hint = None
        if self._hold_job is not None:
            cancel = getattr(self.root, "after_cancel", None)
            if callable(cancel):
                cancel(self._hold_job)
            self._hold_job = None
        if key is not None:
            self._draw_fill(key)
        pending, self._pending_state = self._pending_state, None
        if pending is not None:
            self.render(pending)

    def _draw_fill(self, key: str) -> None:
        fill = self._hold_fills.get(key)
        if fill is None or not fill.winfo_exists():
            return
        progress = self._hold.progress(self._clock()) if self._hold_key == key else 0.0
        if progress <= 0:
            fill.place_forget()
        else:
            fill.place(x=0, y=0, relheight=1, relwidth=progress)
