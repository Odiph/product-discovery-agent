"""Draws the NEW CALL picker and the NEW PROJECT form (UX redesign phase 1).

Mockups: docs/superpowers/specs/2026-12-13-ux-redesign-mockups/flow-b.html
screens 1-2 and nesting.html screen 1. Kept out of `window.py` so that file
stays readable; it draws into an `OverlayWindow` through that window's own
helpers (`_label`, `_link`, `_f`, `_px`, the hold control) and reports every
click through its injected callbacks. Like the rest of the window it decides
nothing: which row is selected, which call type is on and whether demos show
all come from the controller.
"""

from __future__ import annotations

import tkinter as tk
from datetime import datetime
from typing import Any, Callable, Optional, Sequence

from app.overlay.model import (
    CALL_INTERVIEW_SUB,
    CALL_INTERVIEW_TEXT,
    CALL_TRANSCRIPT_SUB,
    CALL_TRANSCRIPT_TEXT,
    CANCEL_TEXT,
    FILE_HERE_TEXT,
    FILE_UNDER_HEADING,
    HIDE_DEMOS_TEXT,
    HOLD_TO_START_TEXT,
    NEW_PROJECT_CREATE,
    NEW_PROJECT_FOOTNOTE,
    NEW_PROJECT_HEADING,
    NEW_PROJECT_NAME_LABEL,
    NEW_PROJECT_OUTCOME_LABEL,
    NEW_PROJECT_ROW,
    PICKER_HEADING,
    PICKER_RECENT,
    RECORD_HINT_TEXT,
    SHOW_DEMOS_TEXT,
    OverlayState,
)
from app.overlay.picker_model import PickerRow, row_detail
from app.overlay.picker_prefs import CALL_INTERVIEW, CALL_TRANSCRIPT
from app.overlay.theme import (
    ACCENT_COACH,
    ACCENT_HINT,
    BG,
    BG_BUTTON,
    BG_PANEL,
    FG,
    FG_DIM,
    FONT_BODY,
    FONT_LABEL,
    FONT_RECORD,
    FONT_SWITCH,
    FONT_TITLE,
    PAD,
    PICKER_WIDTH,
)

# A sub-project sits this far right of its parent, per level below the top.
INDENT_PX = 18
GROUP_GLYPH = "▾ "
DEMO_SUFFIX = " · demo"
LINK_SEPARATOR = " · "


def _clickable(widgets: "Sequence[Any]", action: "Callable[[], None]") -> None:
    """A plain click on any part of a control. "break" so the press never
    also begins a window drag."""
    def _clicked(_event: Any = None) -> str:
        action()
        return "break"

    for widget in widgets:
        widget.configure(cursor="hand2")
        widget.bind("<Button-1>", _clicked)


def _heading(win: Any, text: str, *, top: int) -> None:
    win._label(win._body, text, font=win._f(FONT_TITLE), fg=FG_DIM).pack(fill="x", padx=PAD, pady=(top, 6))


def _width_floor(win: Any) -> None:
    """Keeps the panel at the mockup's width even with short labels."""
    tk.Frame(win._body, bg=BG, width=win._px(PICKER_WIDTH), height=0).pack()


def _draw_row(win: Any, row: PickerRow, selected: Optional[str], now: datetime) -> None:
    chosen = row.path == selected
    outline = ACCENT_COACH if chosen else BG
    frame = tk.Frame(win._body, bg=BG_PANEL, highlightthickness=2,
                     highlightbackground=outline, highlightcolor=outline)
    indent = INDENT_PX * max(0, row.depth - 1)
    frame.pack(fill="x", padx=(PAD + indent, PAD), pady=1)
    text = (GROUP_GLYPH + row.label) if row.is_group else row.label + (DEMO_SUFFIX if row.demo else "")
    name = win._label(frame, text, font=win._f(FONT_BODY), fg=FG_DIM if row.is_group else FG, bg=BG_PANEL)
    name.pack(side="left", padx=8, pady=4)
    parts = [frame, name]
    detail = row_detail(row, now)
    if detail:
        info = win._label(frame, detail, font=win._f(FONT_LABEL), fg=FG_DIM, bg=BG_PANEL)
        info.pack(side="right", padx=8)
        parts.append(info)
    # A group (a parent that holds no calls itself) only carries its children.
    if not row.is_group:
        _clickable(parts, lambda p=row.path: win._on_row_selected(p))


def _draw_switch(win: Any, call_type: str) -> None:
    switch = tk.Frame(win._body, bg=BG_PANEL)
    switch.pack(fill="x", padx=PAD, pady=(10, 10))
    for kind, title, sub in ((CALL_INTERVIEW, CALL_INTERVIEW_TEXT, CALL_INTERVIEW_SUB),
                             (CALL_TRANSCRIPT, CALL_TRANSCRIPT_TEXT, CALL_TRANSCRIPT_SUB)):
        on = kind == call_type
        bg = BG_BUTTON if on else BG_PANEL
        segment = tk.Frame(switch, bg=bg)
        segment.pack(side="left", fill="x", expand=True, padx=3, pady=3)
        top = tk.Label(segment, text=title, font=win._f(FONT_SWITCH), fg=FG if on else FG_DIM, bg=bg)
        top.pack(pady=(5, 0))
        bottom = tk.Label(segment, text=sub, font=win._f(FONT_LABEL), fg=FG_DIM, bg=bg)
        bottom.pack(pady=(0, 5))
        _clickable((segment, top, bottom), lambda k=kind: win._on_call_type_selected(k))


def _draw_footer(win: Any, links: "Sequence[tuple[str, Callable[[], None]]]") -> None:
    footer = tk.Frame(win._body, bg=BG)
    footer.pack(pady=(8, PAD))
    for index, (text, action) in enumerate(links):
        if index:
            win._label(footer, LINK_SEPARATOR, font=win._f(FONT_LABEL), fg=FG_DIM).pack(side="left")
        win._link(footer, text, action, bg=BG).pack(side="left")


def _draw_file_mode(win: Any, rows: "Sequence[PickerRow]", selected: Optional[str]) -> None:
    """The call-done card's "File under ›": the same rows, one plain FILE
    HERE (moving a saved call is undoable, so no hold), and Cancel back to the
    card. No call-type switch, no new project: nothing is being started."""
    _heading(win, FILE_UNDER_HEADING, top=PAD)
    now = datetime.now()
    for row in rows:
        _draw_row(win, row, selected, now)
    here = tk.Frame(win._body, bg=BG_BUTTON)
    here.pack(fill="x", padx=PAD, pady=(12, 0))
    here_label = tk.Label(here, text=FILE_HERE_TEXT, font=win._f(FONT_RECORD), fg=FG, bg=BG_BUTTON)
    here_label.pack(pady=10)
    _clickable((here, here_label), win._on_file_here)
    _draw_footer(win, ((CANCEL_TEXT, win._on_picker_cancelled),))


def draw_picker(win: Any, rows: "Sequence[PickerRow]", selected: Optional[str], call_type: str,
                show_demos: bool, mode: str = "start") -> None:
    """Screen 1: NEW CALL, the rows (last project already selected), + New
    project, the call-type switch, the held start, demos and Cancel. No hint
    paragraphs: what each choice means is on the switch itself. `mode="file"`
    is the call-done card's File under list instead."""
    _width_floor(win)
    if mode == "file":
        _draw_file_mode(win, rows, selected)
        return
    _heading(win, PICKER_HEADING, top=PAD)
    win._label(win._body, PICKER_RECENT, font=win._f(FONT_LABEL), fg=FG_DIM).pack(fill="x", padx=PAD, pady=(0, 4))
    now = datetime.now()
    for row in rows:
        _draw_row(win, row, selected, now)

    new = tk.Frame(win._body, bg=BG, highlightthickness=1, highlightbackground=BG_BUTTON, highlightcolor=BG_BUTTON)
    new.pack(fill="x", padx=PAD, pady=(4, 0))
    new_label = win._label(new, NEW_PROJECT_ROW, font=win._f(FONT_BODY), fg=FG)
    new_label.pack(side="left", padx=8, pady=4)
    _clickable((new, new_label), win._on_new_project_requested)

    _draw_switch(win, call_type)

    control, parts, fill = win._hold_control(win._body, HOLD_TO_START_TEXT, win._f(FONT_RECORD), big=True)
    control.pack(fill="x", padx=PAD)
    if selected is not None:
        win._arm_hold("start", parts, win._on_start_held, RECORD_HINT_TEXT, fill)
        # Enter held does the same as the pointer held.
        control.focus_set()

    _draw_footer(win, (
        (HIDE_DEMOS_TEXT if show_demos else SHOW_DEMOS_TEXT, win._on_show_demos_toggled),
        (CANCEL_TEXT, win._on_picker_cancelled),
    ))
    win._draw_hint(win._px(PICKER_WIDTH))


def _field(win: Any, label: str, variable: Any, submit: "Callable[[], None]") -> Any:
    win._label(win._body, label, font=win._f(FONT_LABEL), fg=FG_DIM).pack(fill="x", padx=PAD, pady=(6, 2))
    entry = tk.Entry(win._body, textvariable=variable, font=win._f(FONT_BODY), fg=FG, bg=BG_PANEL,
                     insertbackground=FG, relief="flat", highlightthickness=1,
                     highlightbackground=BG_BUTTON, highlightcolor=ACCENT_COACH)
    entry.pack(fill="x", padx=PAD, ipady=4)
    entry.bind("<Return>", lambda _e: submit())
    return entry


def draw_new_project(win: Any, state: OverlayState, name_var: Any, outcome_var: Any) -> None:
    """Screen 2: a name and an optional one-line outcome. A refused name keeps
    what was typed (the variables live on the window) and says why, in the
    hint colour: it is something to fix, not a failure."""
    def submit() -> None:
        win._on_new_project_submitted(name_var.get(), outcome_var.get())

    _width_floor(win)
    _heading(win, NEW_PROJECT_HEADING, top=PAD)
    name = _field(win, NEW_PROJECT_NAME_LABEL, name_var, submit)
    if state.error:
        win._label(win._body, state.error, font=win._f(FONT_LABEL), fg=ACCENT_HINT,
                   wraplength=win._px(PICKER_WIDTH)).pack(fill="x", padx=PAD, pady=(2, 0))
    _field(win, NEW_PROJECT_OUTCOME_LABEL, outcome_var, submit)

    create = tk.Frame(win._body, bg=BG_BUTTON)
    create.pack(fill="x", padx=PAD, pady=(12, 0))
    create_label = tk.Label(create, text=NEW_PROJECT_CREATE, font=win._f(FONT_RECORD), fg=FG, bg=BG_BUTTON)
    create_label.pack(pady=10)
    _clickable((create, create_label), submit)

    win._label(win._body, NEW_PROJECT_FOOTNOTE, font=win._f(FONT_LABEL), fg=FG_DIM).pack(padx=PAD, pady=(8, 0))
    _draw_footer(win, ((CANCEL_TEXT, win._on_new_project_cancelled),))
    name.focus_set()
