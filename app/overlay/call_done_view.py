"""Draws the call-done card (UX redesign phase 3, revised 2026-12-15).

Mockup: docs/superpowers/specs/2026-12-13-ux-redesign-mockups/flow-b.html
screen 4, with the revision's buttons. Kept out of `window.py` (already past
800 lines); it draws into an `OverlayWindow` through that window's helpers and
reports clicks through its injected callbacks, deciding nothing itself.

Never drawn in the failure colour: a card means the call stopped cleanly and
was saved. A failed stop never reaches here (the controller keeps the red idle
state for it).
"""

from __future__ import annotations

import tkinter as tk
from typing import Any

from app.overlay.model import (
    CALL_DONE_HEADING,
    CLOSE_TEXT,
    COPY_DEBRIEF_TEXT,
    COVERED_TEXT,
    FILE_UNDER_TEXT,
    FILED_UNDER_TEXT,
    MARKS_DONE_TEXT,
    NEW_CALL_TEXT,
    OverlayState,
    format_length,
)
from app.overlay.picker_view import _clickable, _draw_footer, _width_floor
from app.overlay.theme import ACCENT_COACH, BG, BG_BUTTON, FG, FG_DIM, FONT_BODY, FONT_LABEL, FONT_RECORD, FONT_TITLE, PAD, PICKER_WIDTH


def _wrap(win: Any) -> int:
    """Text width inside the card: the picker's width less the side padding,
    so wrapped lines never widen it."""
    return win._px(PICKER_WIDTH) - 2 * PAD


def draw_call_done(win: Any, state: OverlayState) -> None:
    """CALL DONE · length · SAVED, where it is filed (with File under ›), the
    script covered for a scripted call, COPY DEBRIEF COMMAND, then New call ·
    Close and the card's note (Copied, or why a move was refused)."""
    _width_floor(win)
    heading = CALL_DONE_HEADING.format(length=format_length(state.done_length_s))
    win._label(win._body, heading, font=win._f(FONT_TITLE), fg=ACCENT_COACH).pack(fill="x", padx=PAD, pady=(PAD, 8))

    # Wrapped at the picker's width, the link on its own line: a long project
    # name must not widen the card.
    win._label(win._body, FILED_UNDER_TEXT.format(label=state.done_label or state.done_project or ""),
               font=win._f(FONT_BODY), fg=FG, wraplength=_wrap(win),
               ).pack(fill="x", padx=PAD)
    win._link(win._body, FILE_UNDER_TEXT, win._on_file_under, bg=BG).pack(anchor="w", padx=PAD, pady=(2, 0))

    if state.done_covered is not None:
        k, n = state.done_covered
        win._label(win._body, COVERED_TEXT.format(k=k, n=n), font=win._f(FONT_LABEL),
                   fg=FG_DIM).pack(fill="x", padx=PAD, pady=(4, 0))
    if state.done_marks:
        # Any call that was marked (UX redesign phase 2), Just transcript or not.
        win._label(win._body, MARKS_DONE_TEXT.format(n=state.done_marks), font=win._f(FONT_LABEL),
                   fg=FG_DIM).pack(fill="x", padx=PAD, pady=(4, 0))

    copy = tk.Frame(win._body, bg=BG_BUTTON)
    copy.pack(fill="x", padx=PAD, pady=(12, 0))
    copy_label = tk.Label(copy, text=COPY_DEBRIEF_TEXT, font=win._f(FONT_RECORD), fg=FG, bg=BG_BUTTON)
    copy_label.pack(pady=10)
    _clickable((copy, copy_label), win._on_copy_debrief)

    _draw_footer(win, ((NEW_CALL_TEXT, win._on_card_new_call), (CLOSE_TEXT, win._on_card_close)))
    if state.done_note:
        win._label(win._body, state.done_note, font=win._f(FONT_LABEL), fg=FG_DIM,
                   wraplength=_wrap(win)).pack(fill="x", padx=PAD, pady=(0, PAD))
