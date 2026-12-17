"""Draws the live panel ("Focus") and the pill (UX redesign phase 2).

Mockup: docs/superpowers/specs/2026-12-13-ux-redesign-mockups/live-health.html
screens A-D and the pill. Top to bottom: the header (dot, timer, project,
`⋯`, fold), the health line (You / Them meters and one word), the problem
card, the body for the kind of call, and HOLD TO STOP.

Kept out of `window.py` like `picker_view.py`: it draws into an
`OverlayWindow` through the window's own helpers (`_label`, `_link`, `_f`,
`_px`, the hold control) and decides nothing. What to show comes from
`app/overlay/health.py`, `panel_menu.py` and the state's own properties.
"""
from __future__ import annotations

import tkinter as tk
from typing import Any

from app.overlay.floater_model import floater_view
from app.overlay.health import Card, health_view, problem_card
from app.overlay.model import (
    CAPTION_LABELS,
    CAPTIONS_FOLDED_GLYPH,
    CAPTIONS_OPEN_GLYPH,
    CAPTIONS_TEXT,
    COACH_GENERAL_OFF_HINT,
    COACH_SUGGESTS_TEXT,
    HOLD_TO_STOP_TEXT,
    MARK_ASKED_TEXT,
    MARK_BUTTON_TEXT,
    NEXT_HEADING_TEXT,
    NEXT_TEXT,
    NO_COACH_LIVE_TEXT,
    STAR_GLYPH,
    STOP_HINT_TEXT,
    OverlayState,
    cut_caption,
    format_elapsed,
)
from app.overlay.theme import (
    ACCENT,
    ACCENT_COACH,
    ACCENT_HINT,
    ACCENT_OK,
    BG,
    BG_BUTTON,
    BG_CAPTIONS,
    BG_PANEL,
    CAPTION_THEM,
    COVERAGE_CELLS,
    CAPTION_YOU,
    FG,
    FG_DIM,
    FONT_BODY,
    FONT_CAPTION,
    FONT_GLYPH,
    FONT_LABEL,
    FONT_QUESTION,
    FONT_TIMER,
    FONT_TITLE,
    PAD,
    WRAP_PX,
)

MENU_GLYPH = "\u22ef"
# Caption rows: three under a question or a suggestion, five when the
# captions are the whole body (Just transcript).
CAPTION_ROWS = 3
CAPTION_ROWS_TRANSCRIPT = 5
_TONE = {"ok": ACCENT_OK, "warn": ACCENT_HINT, "bad": ACCENT, "dim": FG_DIM}
_CARD_BORDER = {"warn": ACCENT_HINT, "bad": ACCENT, "info": BG_BUTTON}
# A card's text wraps inside the NARROWEST panel (about 368 px less its
# padding), so a long card never widens the window (review, 2026-12-17).
CARD_WRAP_PX = 300


def meter(win: Any, parent: Any, bars: int, *, warn: bool, bg: str) -> Any:
    """Four small rising bars, `bars` of them lit: green, or amber on the
    side the health line says has a problem."""
    frame = tk.Frame(parent, bg=bg)
    lit = ACCENT_HINT if warn else ACCENT_OK
    for index in range(4):
        tk.Frame(frame, bg=lit if index < bars else BG_BUTTON, width=win._px(3),
                 height=win._px(4 + 2 * index)).pack(side="left", anchor="s", padx=(0, 1))
    return frame


def coverage_bar(win: Any, parent: Any, asked: int, total: int, *, bg: str,
                 cells: int = COVERAGE_CELLS, cell_px: int = 3, height: int = 8) -> Any:
    """The banner's segmented bar, in small: `asked` of `total`, in clay."""
    count = max(1, min(total, cells))
    lit = round(count * asked / total) if total else 0
    gap = 2
    canvas = tk.Canvas(parent, width=count * (cell_px + gap) - gap, height=height, bg=bg,
                       highlightthickness=0, borderwidth=0)
    for index in range(count):
        x0 = index * (cell_px + gap)
        canvas.create_rectangle(x0, 0, x0 + cell_px, height, width=0,
                                fill=ACCENT_COACH if index < lit else BG_BUTTON)
    return canvas


# --- the pill --------------------------------------------------------------------------


def draw_floater(win: Any, state: OverlayState) -> None:
    """Record dot and timer, the meters, then one of a problem word, the survey
    progress or the marks count. Amber border on a problem. Nothing on it is
    a control: a click opens the panel, a drag moves it."""
    view = floater_view(state)
    border = ACCENT_HINT if view.problem else BG_BUTTON
    pill = tk.Frame(win._body, bg=BG, highlightthickness=2, highlightbackground=border,
                    highlightcolor=border, cursor="hand2")
    pill.pack()
    row = tk.Frame(pill, bg=BG)
    row.pack(padx=8, pady=4)
    win._label(row, "\u25cf", font=FONT_LABEL, fg=ACCENT).pack(side="left", padx=(0, 4))
    win._label(row, view.timer, font=FONT_TIMER, fg=FG).pack(side="left", padx=(0, 10))
    if view.you_bars is not None:
        meter(win, row, view.you_bars, warn=False, bg=BG).pack(side="left", padx=(0, 4))
    meter(win, row, view.them_bars, warn=False, bg=BG).pack(side="left", padx=(0, 8))
    colour = ACCENT_HINT if view.tail_warn else FG_DIM
    tail = view.tail
    if tail.startswith(STAR_GLYPH):
        # Segoe UI has no star: the glyph is drawn in the symbol font.
        win._label(row, STAR_GLYPH, font=FONT_GLYPH, fg=colour).pack(side="left")
        tail = tail[len(STAR_GLYPH):]
    if tail:
        win._label(row, tail, font=FONT_LABEL, fg=colour).pack(side="left")


# --- the panel -------------------------------------------------------------------------


def draw_recording(win: Any, state: OverlayState) -> None:
    _draw_header(win, state)
    if state.quit_confirming and state.phase != "stopping":
        win._draw_quit_confirm()
    # Health and problems first, outside any coaching guard: an uncoached
    # call is the one that most needs to be told its audio stopped.
    _draw_health(win, state)
    _draw_problem(win, state)
    kind = state.body_kind
    if kind == "scripted":
        _draw_scripted(win, state)
    elif kind == "general":
        _draw_general(win, state)
    elif kind == "transcript":
        _draw_transcript(win, state)
    else:
        win._label(win._body, state.coaching_absence_line, font=win._f(FONT_LABEL), fg=FG_DIM,
                   wraplength=win._px(WRAP_PX)).pack(fill="x", padx=PAD, pady=(0, 6))
        _draw_captions(win, state, kind="scripted", rows=CAPTION_ROWS, foldable=True)
    _draw_stop(win, state)
    win._draw_hint(win._px(WRAP_PX))


def _draw_header(win: Any, state: OverlayState) -> None:
    header = tk.Frame(win._body, bg=BG)
    header.pack(fill="x", padx=PAD, pady=(PAD, 6))
    win._label(header, "\u25cf", font=win._f(FONT_BODY), fg=ACCENT).pack(side="left", padx=(0, 6))
    win._label(header, format_elapsed(state.elapsed_s), font=win._f(FONT_TIMER), fg=FG).pack(side="left")
    win._label(header, state.project or "", font=win._f(FONT_LABEL), fg=FG_DIM).pack(
        side="left", padx=(10, 0))
    win._fold_control(header, bg=BG).pack(side="right")
    menu = win._label(header, MENU_GLYPH, font=win._f(FONT_GLYPH), fg=FG_DIM, cursor="hand2")
    menu.pack(side="right", padx=(0, 10))
    menu.bind("<Button-1>", win.open_menu)


def _draw_health(win: Any, state: OverlayState) -> None:
    view = health_view(state)
    row = tk.Frame(win._body, bg=BG_PANEL)
    row.pack(fill="x", padx=PAD, pady=(0, 6))
    inner = tk.Frame(row, bg=BG_PANEL)
    inner.pack(fill="x", padx=8, pady=3)
    sides = (("You", view.you_bars, view.you_warn), ("Them", view.them_bars, view.them_warn))
    for name, bars, warn in sides:
        if bars is None:
            continue
        win._label(inner, name, font=win._f(FONT_LABEL), fg=ACCENT_HINT if warn else FG_DIM,
                   bg=BG_PANEL).pack(side="left", padx=(0, 4))
        meter(win, inner, bars, warn=warn, bg=BG_PANEL).pack(side="left", padx=(0, 12))
    win._label(inner, view.word, font=win._f(FONT_LABEL), fg=_TONE[view.tone], bg=BG_PANEL).pack(side="right")
    win._label(inner, "\u25cf", font=win._f(FONT_LABEL), fg=_TONE[view.tone], bg=BG_PANEL).pack(
        side="right", padx=(0, 3))


def _draw_problem(win: Any, state: OverlayState) -> None:
    """The one problem card, or the dim device note when there is none."""
    card = problem_card(state)
    if card is None:
        note = next((item[1] for item in (state.device_item("call"), state.device_item("mic"))
                     if item is not None and item[0] == "note"), None)
        if note is not None:
            win._label(win._body, note, font=win._f(FONT_LABEL), fg=FG_DIM,
                       wraplength=win._px(WRAP_PX)).pack(fill="x", padx=PAD, pady=(0, 6))
        return
    _draw_card(win, card)


def _draw_card(win: Any, card: Card) -> None:
    border = _CARD_BORDER[card.tone]
    frame = tk.Frame(win._body, bg=BG_PANEL, highlightthickness=1, highlightbackground=border,
                     highlightcolor=border)
    frame.pack(fill="x", padx=PAD, pady=(0, 6))
    links = _links(card, win)
    # What happened and the known remedy in ONE wrapped label: side by side
    # they widened the panel by up to 175 px (review, 2026-12-17).
    text = card.what if card.cause is None else f"{card.what} {card.cause}"
    win._label(frame, text, font=win._f(FONT_LABEL), fg=FG, bg=BG_PANEL,
               wraplength=win._px(CARD_WRAP_PX)).pack(fill="x", padx=8, pady=(3, 0))
    if not links:
        tk.Frame(frame, bg=BG_PANEL, height=3).pack(fill="x")
        return
    row = tk.Frame(frame, bg=BG_PANEL)
    row.pack(fill="x", padx=8, pady=(0, 3))
    for text, action in links:
        win._link(row, text, action, bg=BG_PANEL).pack(side="left", padx=(0, 12))


def _links(card: Card, win: Any) -> "list[tuple[str, Any]]":
    links = []
    if card.action is not None and win.sound_settings:
        links.append((card.action, win._on_sound_settings))
    if card.dismiss is not None:
        links.append((card.dismiss, lambda key=card.key: win._on_card_dismissed(key)))
    return links


def _draw_scripted(win: Any, state: OverlayState) -> None:
    head = tk.Frame(win._body, bg=BG)
    head.pack(fill="x", padx=PAD)
    # k is the position of the question on screen: asked and skipped come before it.
    position = min(state.asked_count + state.skipped_count + 1, state.total_count)
    heading = NEXT_TEXT.format(k=position, n=state.total_count) if state.total_count else NEXT_HEADING_TEXT
    win._label(head, heading,
               font=win._f(FONT_TITLE), fg=FG_DIM).pack(side="left")
    if state.total_count:
        coverage_bar(win, head, state.asked_count, state.total_count, bg=BG).pack(side="left", padx=(8, 0))
    # Right to left: undo (while it lasts), skip, then asked › or why it was refused.
    if state.shows_undo:
        win._link(head, "undo", win._on_undo_skip, bg=BG).pack(side="right", padx=(8, 0))
    if state.can_skip:
        win._link(head, "skip \u203a", win._on_skip, bg=BG).pack(side="right", padx=(8, 0))
    if state.asked_note is not None:
        win._label(head, state.asked_note, font=win._f(FONT_LABEL), fg=FG_DIM).pack(side="right")
    elif state.can_mark_asked:
        win._link(head, MARK_ASKED_TEXT, win._on_mark_asked, bg=BG).pack(side="right", padx=(8, 0))
    win._label(win._body, state.question_line, font=win._f(FONT_QUESTION), fg=FG,
               wraplength=win._px(WRAP_PX)).pack(fill="x", padx=PAD, pady=(0, 2))
    if state.script_paused_line:
        win._label(win._body, state.script_paused_line, font=win._f(FONT_LABEL), fg=FG_DIM,
                   wraplength=win._px(WRAP_PX)).pack(fill="x", padx=PAD, pady=(0, 4))
    _draw_coach_line(win, state)
    _draw_captions(win, state, kind="scripted", rows=CAPTION_ROWS, foldable=True)


def _draw_general(win: Any, state: OverlayState) -> None:
    win._label(win._body, COACH_SUGGESTS_TEXT, font=win._f(FONT_TITLE), fg=ACCENT_COACH).pack(
        fill="x", padx=PAD)
    _draw_coach_line(win, state)
    if state.coach_mode == "off":
        win._label(win._body, COACH_GENERAL_OFF_HINT, font=win._f(FONT_LABEL), fg=FG_DIM,
                   wraplength=win._px(WRAP_PX)).pack(fill="x", padx=PAD, pady=(0, 4))
    _draw_captions(win, state, kind="general", rows=CAPTION_ROWS, foldable=True)


def _draw_coach_line(win: Any, state: OverlayState) -> None:
    """One coach line under an orange rule: the suggestion, or dim words for
    listening, muted or off."""
    frame = tk.Frame(win._body, bg=BG)
    frame.pack(fill="x", padx=PAD, pady=(0, 4))
    tk.Frame(frame, bg=ACCENT_COACH, width=win._px(3)).pack(side="left", fill="y", padx=(0, 8))
    win._label(frame, state.coach_line, font=win._f(FONT_BODY if state.has_coach_line else FONT_LABEL),
               fg=FG if state.has_coach_line else FG_DIM, wraplength=win._px(WRAP_PX - 12)).pack(
        side="left", fill="x")


def _draw_transcript(win: Any, state: OverlayState) -> None:
    _draw_captions(win, state, kind="transcript", rows=CAPTION_ROWS_TRANSCRIPT, foldable=False)
    button = tk.Frame(win._body, bg=BG_PANEL, cursor="hand2")
    button.pack(fill="x", padx=PAD, pady=(0, 4))
    inner = tk.Frame(button, bg=BG_PANEL, cursor="hand2")
    inner.pack(pady=5)
    star = tk.Label(inner, text=STAR_GLYPH, font=win._f(FONT_GLYPH), fg=ACCENT_HINT, bg=BG_PANEL, cursor="hand2")
    star.pack(side="left", padx=(0, 4))
    label = tk.Label(inner, text=MARK_BUTTON_TEXT, font=win._f(FONT_LABEL), fg=FG, bg=BG_PANEL, cursor="hand2")
    label.pack(side="left")
    for widget in (button, inner, star, label):
        widget.bind("<Button-1>", lambda _e: (win._on_mark(), "break")[1])
    win._label(win._body, NO_COACH_LIVE_TEXT, font=win._f(FONT_LABEL), fg=FG_DIM).pack(
        fill="x", padx=PAD, pady=(0, 2))


def _draw_captions(win: Any, state: OverlayState, *, kind: str, rows: int, foldable: bool) -> None:
    """The newest lines in a fixed-height well: blank rows until they fill,
    so nothing below moves when a line arrives."""
    folded = foldable and win.captions_folded(kind)
    if foldable:
        toggle = tk.Frame(win._body, bg=BG, cursor="hand2")
        toggle.pack(anchor="w", padx=PAD)
        word = win._label(toggle, CAPTIONS_TEXT, font=win._f(FONT_LABEL), fg=FG_DIM, cursor="hand2")
        word.pack(side="left")
        arrow = win._label(toggle, CAPTIONS_FOLDED_GLYPH if folded else CAPTIONS_OPEN_GLYPH,
                           font=win._f(FONT_GLYPH), fg=FG_DIM, cursor="hand2")
        arrow.pack(side="left", padx=(3, 0))
        for widget in (toggle, word, arrow):
            widget.bind("<Button-1>", lambda _e, k=kind: (win.toggle_captions(k), "break")[1])
    if folded:
        return
    well = tk.Frame(win._body, bg=BG_CAPTIONS)
    well.pack(fill="x", padx=PAD, pady=(0, 4))
    shown = state.captions[-rows:]
    newest = state.newest_caption_seq
    for index in range(rows):
        caption = shown[index] if index < len(shown) else None
        row = tk.Frame(well, bg=BG_CAPTIONS)
        row.caption_row = True
        row.pack(fill="x", padx=6, pady=(3 if index == 0 else 0, 3 if index == rows - 1 else 0))
        bar = ACCENT_OK if caption is not None and caption.seq == newest else BG_CAPTIONS
        tk.Frame(row, bg=bar, width=2).pack(side="left", fill="y", padx=(0, 5))
        if caption is None:
            win._label(row, " ", font=win._f(FONT_CAPTION), bg=BG_CAPTIONS).pack(side="left")
            continue
        who = CAPTION_LABELS.get(caption.speaker, "")
        win._label(row, who, font=win._f(FONT_TITLE),
                   fg=CAPTION_YOU if caption.speaker == "interviewer" else CAPTION_THEM,
                   bg=BG_CAPTIONS).pack(side="left", padx=(0, 4))
        win._label(row, cut_caption(caption.text), font=win._f(FONT_CAPTION),
                   fg=FG_DIM if caption.speaker == "interviewer" else FG, bg=BG_CAPTIONS).pack(side="left")


def _draw_stop(win: Any, state: OverlayState) -> None:
    if state.phase == "stopping":
        tk.Label(win._body, text="stopping...", font=win._f(FONT_TITLE), fg=FG_DIM, bg=BG_PANEL,
                 pady=8).pack(fill="x", padx=PAD, pady=(2, PAD))
        return
    # Held, like the start: a stray click here would end a live call.
    stop, parts, fill = win._hold_control(win._body, HOLD_TO_STOP_TEXT, win._f(FONT_TITLE), big=False)
    stop.pack(fill="x", padx=PAD, pady=(0, PAD))
    win._arm_hold("stop", parts, win._on_stop_pressed, STOP_HINT_TEXT, fill)
