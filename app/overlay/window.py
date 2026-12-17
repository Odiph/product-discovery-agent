"""The tkinter window: three states, drawn flat and large.

Read this alongside `model.py`, which holds every rule about WHAT to show.
This file is only about putting it on screen and getting clicks back.

**Colour and type are constants at the top, not scattered literals.** The
window has no stylesheet, so this block is the stylesheet; a value used in two
places has to be named here or the two drift.
"""

from __future__ import annotations

import logging
import time
import tkinter as tk
from typing import Any, Callable, Optional, Sequence

from app.overlay import call_done_view, picker_view, recording_view
from app.overlay import sound_settings as sound_settings_mod
from app.overlay.floater_model import (
    is_click,
    on_a_monitor as _on_a_monitor,
    snap,
)
from app.overlay.visibility import bring_on_screen, monitor_work_areas, parse_position
from app.overlay.model import (
    HINT_VISIBLE_MS,
    QUIT_CONFIRM_NO,
    QUIT_CONFIRM_TEXT,
    QUIT_CONFIRM_YES,
    QUIT_WHILE_RECORDING_HINT_TEXT,
    STATE_CALL_DONE,
    STATE_NEW_PROJECT,
    STATE_PICKING,
    OverlayState,
    quit_is_allowed,
)

from app.overlay.hold import Hold
from app.overlay.hold_control import HoldControls
from app.overlay.panel_menu import panel_menu
from app.overlay.picker_model import PickerRow
from app.overlay.picker_prefs import CALL_INTERVIEW
from app.overlay.theme import (  # noqa: F401 -- re-exported: tests read window.BG etc.
    WINDOW_ALPHA,
    BG,
    BG_PANEL,
    BG_BUTTON,
    FG,
    FG_DIM,
    ACCENT,
    ACCENT_COACH,
    ACCENT_HINT,
    ACCENT_OK,
    FOLD_GLYPH,
    FLOATER_NAME,
    COVERAGE_CELLS,
    EXPANDED_SCALE,
    FONT_LABEL,
    FONT_BODY,
    FONT_QUESTION,
    FONT_TIMER,
    FONT_RECORD,
    FONT_TITLE,
    FONT_GLYPH,
    FRAME_PX,
    PAD,
    WRAP_PX,
    IDLE_WIDTH,
    RECORDING_WIDTH,
)

logger = logging.getLogger(__name__)

# How often a shown overlay checks it is still on a monitor (`watch_visibility`).
VISIBILITY_CHECK_MS = 2000
# Checks skipped for a press in progress before checking anyway (10s).
VISIBILITY_MAX_SKIPS = 5




def _position_of(root: Any) -> "Optional[tuple[int, int]]":
    try:
        return parse_position(root.geometry())
    except Exception:  # noqa: BLE001 -- a headless/fake root need not have it
        return None


class OverlayWindow(HoldControls):
    """Owns the tkinter root and redraws it from an `OverlayState`.

    Every callback is injected. The window never starts a recording, never
    reads a project directory and never touches a subprocess -- it reports
    that a button was pressed, which is what keeps the whole surface
    driveable from a test without a display."""

    def __init__(
        self,
        *,
        on_record_pressed: "Callable[[], None]",
        on_stop_pressed: "Callable[[], None]",
        on_row_selected: "Callable[[str], None]" = lambda _path: None,
        on_call_type_selected: "Callable[[str], None]" = lambda _kind: None,
        on_show_demos_toggled: "Callable[[], None]" = lambda: None,
        on_start_held: "Callable[[], None]" = lambda: None,
        on_picker_cancelled: "Callable[[], None]" = lambda: None,
        on_new_project_requested: "Callable[[], None]" = lambda: None,
        on_new_project_submitted: "Callable[[str, str], None]" = lambda _name, _outcome: None,
        on_new_project_cancelled: "Callable[[], None]" = lambda: None,
        on_copy_debrief: "Callable[[], None]" = lambda: None,
        on_file_under: "Callable[[], None]" = lambda: None,
        on_file_here: "Callable[[], None]" = lambda: None,
        on_card_new_call: "Callable[[], None]" = lambda: None,
        on_card_close: "Callable[[], None]" = lambda: None,
        on_mic_toggled: "Callable[[], None]" = lambda: None,
        on_coach_mode: "Callable[[str], None]" = lambda _mode: None,
        on_coach_hide: "Callable[[], None]" = lambda: None,
        on_skip: "Callable[[], None]" = lambda: None,
        on_undo_skip: "Callable[[], None]" = lambda: None,
        on_mark_asked: "Callable[[], None]" = lambda: None,
        on_share_tab: "Callable[[], None]" = lambda: None,
        on_mark: "Callable[[], None]" = lambda: None,
        on_card_dismissed: "Callable[[str], None]" = lambda _key: None,
        on_sound_settings: "Callable[[], None]" = sound_settings_mod.open_settings,
        sound_settings: "Optional[bool]" = None,
        captions_folded: "Callable[[str], bool]" = lambda kind: kind == "general",
        on_captions_folded: "Callable[[str, bool], None]" = lambda _kind, _folded: None,
        on_quit: "Callable[[], None]",
        on_hide: "Optional[Callable[[], None]]" = None,
        on_quit_confirmed: "Callable[[], None]" = lambda: None,
        on_quit_cancelled: "Callable[[], None]" = lambda: None,
        root: "Optional[Any]" = None,
        position_memory: "Optional[Any]" = None,
        clock: "Callable[[], float]" = time.monotonic,
        on_a_monitor: "Callable[[int, int], bool]" = _on_a_monitor,
        monitor_areas: "Callable[[], Any]" = monitor_work_areas,
    ) -> None:
        self._on_quit_confirmed = on_quit_confirmed
        self._on_quit_cancelled = on_quit_cancelled
        # Wired by the tray build (app/overlay/__main__.py): a bare Escape
        # then HIDES to the tray instead of quitting. Left out (the README
        # capture tool), Escape still closes the overlay as before.
        self._on_hide = on_hide
        self._on_record_pressed = on_record_pressed
        self._on_row_selected = on_row_selected
        self._on_call_type_selected = on_call_type_selected
        self._on_show_demos_toggled = on_show_demos_toggled
        self._on_start_held = on_start_held
        self._on_picker_cancelled = on_picker_cancelled
        self._on_new_project_requested = on_new_project_requested
        self._on_new_project_submitted = on_new_project_submitted
        self._on_new_project_cancelled = on_new_project_cancelled
        self._on_copy_debrief = on_copy_debrief
        self._on_file_under = on_file_under
        self._on_file_here = on_file_here
        self._on_card_new_call = on_card_new_call
        self._on_card_close = on_card_close
        self._picker_mode = "start"
        self._on_stop_pressed = on_stop_pressed
        self._on_mic_toggled = on_mic_toggled
        self._on_coach_mode = on_coach_mode
        self._on_coach_hide = on_coach_hide
        self._on_skip = on_skip
        self._on_undo_skip = on_undo_skip
        self._on_mark_asked = on_mark_asked
        self._on_share_tab = on_share_tab
        self._on_mark = on_mark
        self._on_card_dismissed = on_card_dismissed
        self._on_sound_settings = on_sound_settings
        # Whether this OS can open its sound settings: the cards' fix link.
        self.sound_settings = sound_settings_mod.supported() if sound_settings is None else sound_settings
        self.captions_folded = captions_folded
        self._on_captions_folded = on_captions_folded
        self._on_quit = on_quit

        self.root = root if root is not None else tk.Tk()
        self.root.title("Interview")
        self.root.configure(bg=BG)
        # Borderless + always-on-top + translucent: the three attributes that
        # make this an overlay rather than a window. `overrideredirect` also
        # removes the close button, which is why `_bind_dragging` below has
        # to provide moving and quitting by hand.
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.attributes("-alpha", WINDOW_ALPHA)

        self._body = tk.Frame(self.root, bg=BG, highlightthickness=FRAME_PX,
                              highlightbackground=BG_BUTTON, highlightcolor=BG_BUTTON)
        self._body.pack(fill="both", expand=True)
        self._drag_origin: "tuple[int, int]" = (0, 0)
        self._bind_dragging()

        # Bigger-on-click. Kept HERE and not in `OverlayState`, deliberately:
        # every field on that dataclass is something the interview produced,
        # and it is what `model.py`'s headless tests assert over. How large the
        # operator likes their window is a property of the window, survives no
        # session, and must never be able to change what a test of the coach's
        # own state can see.
        self._expanded = False

        # What the picker draws, as the controller last set it. There is NO
        # pre-flight capture-mode state here: see `_draw_picking`.
        self._rows: "tuple[PickerRow, ...]" = ()
        self._selected: "Optional[str]" = None
        self._call_type = CALL_INTERVIEW
        self._show_demos = False
        # The new-project form's text. On the window, not in the widgets, so
        # a refused name (which redraws the form) keeps what was typed.
        self._name_var = tk.StringVar(master=self.root)
        self._outcome_var = tk.StringVar(master=self.root)
        # The one control being held, if any (`_arm_hold`). While it is held
        # the window does not redraw: a redraw would destroy the control under
        # the pointer, and its release would be lost.
        self._hold = Hold()
        self._hold_key: "Optional[str]" = None
        self._hold_action: "Optional[Callable[[], None]]" = None
        self._hold_hint: "Optional[str]" = None
        self._hold_job: "Optional[Any]" = None
        self._hold_fills: "dict[str, Any]" = {}
        self._pending_state: "Optional[OverlayState]" = None
        self._state = OverlayState()
        self._hint: "Optional[str]" = None
        self._hint_job: "Optional[Any]" = None

        # The floater: a property of the window, like `_expanded`, never of
        # `OverlayState`. `_press_at` is where the current press began; None
        # means "no press of the pill's own", so the release of the click that
        # FOLDED the panel cannot be read as a click that opens it again.
        self.floating = False
        self._positions = position_memory
        self._clock = clock
        self._on_a_monitor = on_a_monitor
        self._monitor_areas = monitor_areas
        self._panel_at: "Optional[tuple[int, int]]" = None
        self._press_at: "Optional[tuple[int, int]]" = None

    # --- window chrome ----------------------------------------------------

    def _bind_dragging(self) -> None:
        """A borderless window has no title bar, so it cannot be moved or
        closed by the usual means. Drag anywhere to move; Escape quits.

        Moving matters more than it sounds: the operator has to be able to
        put this somewhere that is not on top of the customer's face in the
        call window, and where they want it depends on their layout."""
        self.root.bind("<ButtonPress-1>", self._remember_drag_origin)
        self.root.bind("<B1-Motion>", self._drag)
        self.root.bind("<ButtonRelease-1>", self._released)
        # Escape alone must not end a live interview. It is a reflex key, and
        # far easier to hit by accident than the record control the Ctrl guard
        # protects -- guarding the click and leaving this open would defeat
        # the guard. `quit_is_allowed` holds the rule, in model.py, so it can
        # be tested without a display.
        self.root.bind("<Escape>", self._escape_pressed)
        self.root.bind("<Control-Escape>", lambda _event: self._on_quit())
        # Ctrl+Escape is also the Windows Start-menu hotkey and may never
        # reach this window; Ctrl+Q always does.
        self.root.bind("<Control-q>", self._ctrl_q_pressed)
        # Switching away mid-hold must not complete it unseen.
        self.root.bind("<FocusOut>", lambda _event: self._hold_release(hint=False))

    def _ctrl_q_pressed(self, _event: Any = None) -> None:
        """Quits, but never mid-interview: Ctrl+Q is a reflex keystroke aimed at
        whatever app has focus, and the tray brings this window to the front.
        During a recording it says how to stop instead (Ctrl+Escape, or the
        tray's Quit, both deliberate)."""
        if quit_is_allowed(self._state.phase):
            self._on_quit()
            return
        self._show_hint(QUIT_WHILE_RECORDING_HINT_TEXT)

    def _escape_pressed(self, _event: Any = None) -> None:
        if self._state.quit_confirming:
            # Escape answers "no": the safe answer, on the reflex key.
            self._on_quit_cancelled()
            return
        if quit_is_allowed(self._state.phase):
            if self._on_hide is not None:
                self._on_hide()
            else:
                self._on_quit()
            return
        self._show_hint(QUIT_WHILE_RECORDING_HINT_TEXT)

    def show_hint(self, text: str) -> None:
        """A momentary line from the controller ("Just transcript needs a
        project"), drawn like a gesture hint."""
        self._show_hint(text)

    def _show_hint(self, text: str) -> None:
        """Say what the gesture wanted, briefly.

        A click on a held control does nothing, and a control that does
        nothing reads as a broken one. Showing what was expected teaches the
        gesture once instead of every time."""
        self._hint = text
        self.render(self._state)
        after = getattr(self.root, "after", None)
        if callable(after):
            if self._hint_job is not None:
                cancel = getattr(self.root, "after_cancel", None)
                if callable(cancel):
                    cancel(self._hint_job)
            self._hint_job = after(HINT_VISIBLE_MS, self._clear_hint)

    def _clear_hint(self) -> None:
        self._hint_job = None
        if self._hint is None:
            return
        self._hint = None
        self.render(self._state)

    def _remember_drag_origin(self, event: Any) -> None:
        self._drag_origin = (event.x_root, event.y_root)
        self._press_at = (event.x_root, event.y_root)

    def _released(self, event: Any) -> None:
        """On the pill: a click opens the panel, a drag settles against the
        nearest edge and is remembered. Anywhere else: nothing."""
        press, self._press_at = self._press_at, None
        if not self.floating or press is None:
            if press is not None:
                self.ensure_visible()  # the end of a panel drag (2026-12-17)
            return
        if is_click(event.x_root - press[0], event.y_root - press[1]):
            self.unfold()
            return
        self.root.update_idletasks()
        x, y = snap(self.root.winfo_x(), self.root.winfo_y(), self.root.winfo_width(),
                    self.root.winfo_height(), self.root.winfo_screenwidth(), self.root.winfo_screenheight())
        self.root.geometry(f"+{x}+{y}")
        self.ensure_visible()
        if self._positions is not None:
            self._positions.remember(FLOATER_NAME, _position_of(self.root) or (x, y))

    # --- the floater --------------------------------------------------------

    def fold(self, _event: Any = None) -> str:
        """Panel to pill. Only while recording; a no-op otherwise."""
        if self.floating or self._state.phase not in ("recording", "stopping"):
            return "break"
        self.root.update_idletasks()
        panel_x, panel_y, panel_w = self.root.winfo_x(), self.root.winfo_y(), self.root.winfo_width()
        self._panel_at = (panel_x, panel_y)
        self._press_at = None
        self.floating = True
        self._refit()
        self.root.update_idletasks()
        width, height = self.root.winfo_reqwidth(), self.root.winfo_reqheight()
        remembered = self._positions.get(FLOATER_NAME) if self._positions is not None else None
        if remembered is not None and not self._on_a_monitor(*remembered):
            remembered = None
        x, y = remembered if remembered is not None else (panel_x + panel_w - width, panel_y)
        x, y = snap(x, y, width, height, self.root.winfo_screenwidth(), self.root.winfo_screenheight())
        self.root.geometry(f"+{x}+{y}")
        self.ensure_visible()
        return "break"

    def unfold(self) -> None:
        """Pill to panel, back where the panel was."""
        if not self.floating:
            return
        self.floating = False
        # The pill's edge says nothing about where the panel goes: without
        # this the panel first lined up with the pill, then jumped back.
        self._unfolding = True
        try:
            self._refit()
        finally:
            self._unfolding = False
        if self._panel_at is not None:
            self.root.geometry(f"+{self._panel_at[0]}+{self._panel_at[1]}")
        self.ensure_visible()

    def _refit(self) -> None:
        # See `_toggle_size`: an overrideredirect window keeps its old size
        # unless the geometry is released.
        try:
            self.root.geometry("")
        except Exception:  # noqa: BLE001 -- a headless/fake root need not have it
            pass
        self.render(self._state)

    def _draw_floater(self, state: OverlayState) -> None:
        recording_view.draw_floater(self, state)

    def _drag(self, event: Any) -> None:
        # Selecting text in a new-project field is not a window drag.
        if getattr(event.widget, "winfo_class", lambda: "")() == "Entry":
            return
        start_x, start_y = self._drag_origin
        dx, dy = event.x_root - start_x, event.y_root - start_y
        self.root.geometry(f"+{self.root.winfo_x() + dx}+{self.root.winfo_y() + dy}")
        self._drag_origin = (event.x_root, event.y_root)

    def show(self) -> None:
        """Back from the tray, in front of everything, with focus."""
        self.root.deiconify()
        self.root.lift()
        self.root.attributes("-topmost", True)
        self.root.focus_force()
        self.ensure_visible()

    def ensure_visible(self) -> bool:
        """Moves the window back onto a monitor if the part you grab is off
        every one (`visibility.keep_visible`); True when it moved. Never
        raises: it runs from timers and placement paths that must not fail."""
        try:
            return bring_on_screen(self.root, self._monitor_areas)
        except Exception as exc:  # noqa: BLE001 -- see the docstring
            logger.warning("keeping the overlay on screen failed error_type=%s", type(exc).__name__)
            return False

    def watch_visibility(self) -> None:
        """Every VISIBILITY_CHECK_MS while shown, `ensure_visible`: catches a
        monitor unplugged or a resolution change mid-call. Skipped while hidden
        and during a press, so a drag in progress is never yanked -- but only
        for VISIBILITY_MAX_SKIPS checks: a release that never arrived (its
        widget redrawn away) must not switch the watch off for good."""
        skipped = [0]

        def _check() -> None:
            try:
                pressing = self._press_at is not None and skipped[0] < VISIBILITY_MAX_SKIPS
                skipped[0] = skipped[0] + 1 if pressing else 0
                if not pressing and self.root.winfo_viewable():
                    self.ensure_visible()
            except Exception as exc:  # noqa: BLE001 -- the watch must keep watching
                logger.warning("visibility check failed error_type=%s", type(exc).__name__)
            self.root.after(VISIBILITY_CHECK_MS, _check)

        self.root.after(VISIBILITY_CHECK_MS, _check)

    def hide(self) -> None:
        """Into the tray: the window goes, the process and the tray icon stay."""
        self.root.withdraw()

    def place_top_right(self, *, margin: int = 24) -> None:
        """Default position. Top-right because the call window's own controls
        and the speaker's video are usually centre and bottom."""
        self.root.update_idletasks()
        screen_w = self.root.winfo_screenwidth()
        width = self.root.winfo_width()
        self.root.geometry(f"+{screen_w - width - margin}+{margin}")
        self.ensure_visible()

    # --- drawing ----------------------------------------------------------

    def set_picker(self, rows: "Sequence[PickerRow]", selected: "Optional[str]", call_type: str,
                   show_demos: bool = False, mode: str = "start") -> None:
        self._picker_mode = mode
        self._rows = tuple(rows)
        self._selected = selected
        self._call_type = call_type
        self._show_demos = show_demos

    def render(self, state: OverlayState) -> None:
        if self._hold_key is not None:
            # Drawn on release (`_end_hold`): see `_hold` in __init__.
            self._pending_state = state
            self._state = state
            return
        if state.phase == STATE_NEW_PROJECT and self._state.phase != STATE_NEW_PROJECT:
            # Opening the form starts it empty; a redraw while on it keeps the text.
            self._name_var.set("")
            self._outcome_var.set("")
        self._state = state
        self._hold_fills = {}
        keep_edge = not self.floating and not getattr(self, "_unfolding", False)
        right_edge = self._right_edge() if keep_edge else None
        for child in self._body.winfo_children():
            child.destroy()
        unfolded = False
        if self.floating and (state.phase not in ("recording", "stopping") or state.quit_confirming):
            # The pill exists only while recording: the end of one, however it
            # ended, brings the panel back where it was. So does the tray's
            # "Stop the recording and quit?", whose answer is on the panel.
            self.floating = False
            try:
                self.root.geometry("")
                if self._panel_at is not None:
                    self.root.geometry(f"+{self._panel_at[0]}+{self._panel_at[1]}")
            except Exception:  # noqa: BLE001 -- a headless/fake root need not have it
                pass
            unfolded = True
        if self.floating:
            self._draw_floater(state)
        elif state.phase == "recording" or state.phase == "stopping":
            recording_view.draw_recording(self, state)
        elif state.phase == STATE_PICKING:
            self._draw_picking()
        elif state.phase == STATE_NEW_PROJECT:
            picker_view.draw_new_project(self, state, self._name_var, self._outcome_var)
        elif state.phase == STATE_CALL_DONE:
            call_done_view.draw_call_done(self, state)
        else:
            self._draw_idle(state)
        self.root.update_idletasks()
        if right_edge is not None and not self.floating:
            self._keep_right_edge(right_edge)
        if unfolded:
            # The panel back from the pill: its old spot may be off screen
            # now, and the tray's quit question is drawn on it (2026-12-17).
            self.ensure_visible()

    def _right_edge(self) -> "Optional[int]":
        """Where the panel's right edge is, when the panel sits on the right
        half of the main screen (or past it, on a monitor to the right), else
        None. A panel placed top-right that grows when recording starts must
        grow to the LEFT: growing right pushed it off the screen (2026-12-06)."""
        try:
            x = int(self.root.geometry().split("+")[1])
            width = self.root.winfo_reqwidth()
            if x + width / 2 <= self.root.winfo_screenwidth() / 2:
                return None
            return x + width
        except Exception:  # noqa: BLE001 -- a headless/fake root need not have it
            return None

    def _keep_right_edge(self, right_edge: int) -> None:
        try:
            y = int(self.root.geometry().split("+")[2])
            x = right_edge - self.root.winfo_reqwidth()
            if x != int(self.root.geometry().split("+")[1]):
                self.root.geometry(f"+{x}+{y}")
        except Exception:  # noqa: BLE001 -- a headless/fake root need not have it
            pass

    # --- size ------------------------------------------------------------------------

    @property
    def _scale(self) -> float:
        return EXPANDED_SCALE if self._expanded else 1.0

    def _f(self, font):
        """A font tuple at the current scale.

        Rounds rather than truncates, and floors at the original size, so the
        collapsed state is byte-identical to what shipped before this existed
        -- an operator who never clicks the control sees no change at all."""
        if not self._expanded:
            return font
        family, size, *rest = font
        return (family, max(size, int(round(size * self._scale))), *rest)

    def _px(self, value: int) -> int:
        """A pixel dimension at the current scale -- wrap widths and panel
        widths, so text that got bigger also gets more room to wrap into
        rather than becoming a taller column of the same narrow measure."""
        return value if not self._expanded else int(round(value * self._scale))

    def _toggle_size(self, _event=None) -> None:
        """Grow or shrink, then redraw from the SAME state.

        Nothing about the interview changes here: no callback fires, no
        message goes to the coach, and `self._state` is untouched. That is
        what makes this safe to bind to a click during a live recording --
        the worst a misfire can do is resize a window."""
        self._expanded = not self._expanded
        result = "break"  # see the bind in `_size_control` -- swallow the drag
        # `overrideredirect` windows do not re-fit themselves when their
        # children change size, so the geometry has to be released explicitly
        # or the panel keeps its old width and clips the larger text.
        try:
            self.root.geometry("")
        except Exception:  # noqa: BLE001 -- a headless/fake root need not have it
            pass
        self.render(self._state)
        # Stops the root's own drag binding seeing this click. Without it a
        # click that lands a pixel off centre both resizes the window AND
        # starts a drag, so the panel jumps as it grows.
        return result

    def _size_control(self, parent, *, bg):
        """The affordance itself. Both glyphs are drawn in the dim ink rather
        than an accent: this is chrome, and an accent here would compete with
        the recording dot and the coach line for the same glance."""
        label = self._label(
            parent,
            "⤢" if not self._expanded else "⤡",
            font=self._f(FONT_GLYPH), fg=FG_DIM, bg=bg, cursor="hand2",
        )
        label.bind("<Button-1>", self._toggle_size)
        return label

    def _fold_control(self, parent, *, bg):
        label = self._label(parent, FOLD_GLYPH, font=self._f(FONT_GLYPH), fg=FG_DIM, bg=bg, cursor="hand2")
        label.bind("<Button-1>", self.fold)
        return label

    def _label(self, parent, text, *, font, fg=FG, **kwargs):
        return tk.Label(
            parent, text=text, font=font, fg=fg, bg=kwargs.pop("bg", BG),
            anchor="w", justify="left", **kwargs,
        )

    def _draw_idle(self, state: OverlayState) -> None:
        # A filled, bordered block rather than a bare line of text. The old
        # version was a label that happened to be clickable, which left the
        # one control on the whole surface looking like a caption -- and this
        # is the only thing the operator ever does from the idle state.
        button = tk.Frame(self._body, bg=BG_BUTTON, highlightthickness=1,
                          highlightbackground=ACCENT, highlightcolor=ACCENT, cursor="hand2")
        button.pack(fill="x", padx=PAD, pady=(PAD, 6))
        inner = tk.Frame(button, bg=BG_BUTTON)
        inner.pack(fill="x", padx=10, pady=8)
        self._label(inner, "●", font=self._f(FONT_RECORD), fg=ACCENT, bg=BG_BUTTON).pack(side="left", padx=(0, 8))
        self._label(inner, "NEW CALL", font=self._f(FONT_RECORD), fg=FG, bg=BG_BUTTON).pack(side="left")

        # A plain click (UX redesign phase 1): it only opens the picker, and
        # starting is the held button there. On every part of the block, so
        # the whole thing is the target rather than the exact glyph; never on
        # `self._body`, where a drag begins.
        for widget in (button, inner, *inner.winfo_children()):
            widget.bind("<Button-1>", lambda _e: self._on_record_pressed())

        # `overrideredirect` removed the title bar and with it the close
        # button, so Escape is the ONLY way to dismiss this window: said out
        # loud. Shown ONLY here: `quit_is_allowed` refuses a bare Escape while
        # an interview is live, and advertising a key that will refuse is worse
        # than saying nothing. A label, never a button: a stray click near
        # this window must cost nothing.
        self._label(
            self._body,
            f"Esc to {'hide' if self._on_hide else 'close'}",
            font=self._f(FONT_LABEL), fg=FG_DIM,
        ).pack(fill="x", padx=PAD, pady=(0, PAD if not state.error else 6))

        if state.error:
            # ACCENT red, and it does NOT expire -- unlike `_draw_hint`'s
            # amber, which clears itself after HINT_VISIBLE_MS. This carries
            # things like "the interview was cut short before it flushed",
            # which must still be on screen whenever the operator next looks
            # at the window. Two different colours for a persistent warning
            # and a momentary nudge, on purpose.
            #
            # A clean stop ("closed") is not a failure, and is drawn dim (UX
            # redesign phase 1: drawn red, it read as a crash).
            self._label(
                self._body, state.error, font=self._f(FONT_LABEL),
                fg=ACCENT if state.error_is_failure else FG_DIM, wraplength=self._px(IDLE_WIDTH),
            ).pack(fill="x", padx=PAD, pady=(0, PAD))
        # A `failed` status that arrives late (the socket outliving the run)
        # is still worth showing here. It costs one call and no state-machine
        # change: `has_status_line` is False on a fresh state, so an ordinary
        # idle surface is unchanged.
        self._draw_status(state)
        self._draw_hint(IDLE_WIDTH)

    def _draw_status(self, state: OverlayState) -> None:
        """What the capture is doing, when it is not simply fine.

        Three situations, drawn distinguishably: healthy is ABSENT (a
        permanent status line is one more thing to learn to ignore), degraded
        is ACCENT_HINT amber, failure is ACCENT red.

        The colour split is not decoration. ACCENT is the recording dot and
        genuine failure; painting a muted microphone with it makes a degraded
        stream -- where capture is running perfectly and the audio reaching it
        is wrong -- look like a crash. Amber already means "attention, not
        failure" everywhere else on this surface."""
        if not state.has_status_line:
            return
        self._label(
            self._body, state.status_line, font=self._f(FONT_LABEL),
            fg=ACCENT if state.status_is_failure else ACCENT_HINT,
            wraplength=self._px(WRAP_PX),
        ).pack(fill="x", padx=PAD, pady=(0, 8))

    def _draw_hint(self, wrap: int) -> None:
        if self._hint is None:
            return
        self._label(
            self._body, self._hint, font=self._f(FONT_LABEL), fg=ACCENT_HINT, wraplength=wrap,
        ).pack(fill="x", padx=PAD, pady=(0, PAD))

    def _draw_picking(self) -> None:
        """The NEW CALL picker (`picker_view.draw_picker`).

        **A "system audio only -- no microphone" checkbox used to sit here.**
        It worked exactly as built, and the operator missed it on two
        consecutive recordings anyway and shipped 67% speaker bleed both
        times, which is what produced `_draw_microphone` on the recording
        panel. One concept, one control, on the panel where it stays visible:
        nothing about the microphone comes back to the picker. A recording
        that must never touch the device still has `--only interviewee` on
        the CLI."""
        picker_view.draw_picker(self, self._rows, self._selected, self._call_type, self._show_demos,
                                mode=self._picker_mode)

    def copy_to_clipboard(self, text: str) -> None:
        """Puts `text` on the system clipboard through Tk, which writes it as
        Unicode: no terminal in the way to reverse right-to-left text."""
        self.root.clipboard_clear()
        self.root.clipboard_append(text)
        self.root.update()

    def _link(self, parent, text: str, action: "Callable[[], None]", *, bg) -> Any:
        """A small text control: a plain click, no Ctrl guard, because every
        coach and skip action can be undone. Returns "break" so the click never
        also starts a window drag (the size control's reason)."""
        label = self._label(parent, text, font=self._f(FONT_LABEL), fg=FG_DIM, bg=bg, cursor="hand2")

        def _clicked(_event=None):
            action()
            return "break"

        label.bind("<Button-1>", _clicked)
        return label

    def _draw_quit_confirm(self) -> None:
        """Right under the REC row, where the eye already is. Plain clicks:
        the question itself is the guard, and the recording runs on until
        it is answered."""
        row = tk.Frame(self._body, bg=BG_PANEL)
        row.pack(fill="x", padx=PAD, pady=(0, 8))
        self._label(row, QUIT_CONFIRM_TEXT, font=self._f(FONT_LABEL), fg=ACCENT, bg=BG_PANEL).pack(
            side="left", padx=8, pady=6)
        self._link(row, QUIT_CONFIRM_NO, self._on_quit_cancelled, bg=BG_PANEL).pack(side="right", padx=(8, 8))
        self._link(row, QUIT_CONFIRM_YES, self._on_quit_confirmed, bg=BG_PANEL).pack(side="right")

    # --- the live panel's menu and captions (UX redesign phase 2) -------------------

    def build_menu(self) -> Any:
        """The `⋯` menu for the current state (`panel_menu`), as a `tk.Menu`.
        Built fresh on every open, so it can never offer a stale action."""
        menu = tk.Menu(self.root, tearoff=0, bg=BG_PANEL, fg=FG, activebackground=BG_BUTTON,
                       activeforeground=FG, font=self._f(FONT_LABEL))
        for item in panel_menu(self._state, sound_settings=self.sound_settings):
            menu.add_command(label=item.label, command=lambda action=item.action: self._menu_action(action),
                             state="normal" if item.enabled else "disabled")
        return menu

    def open_menu(self, event: Any = None) -> str:
        menu = self.build_menu()
        try:
            x = event.x_root if event is not None else self.root.winfo_pointerx()
            y = event.y_root if event is not None else self.root.winfo_pointery()
            menu.tk_popup(x, y)
        finally:
            menu.grab_release()
        # Not a window drag.
        return "break"

    def _menu_action(self, action: str) -> None:
        if action.startswith("coach:"):
            mode = action.split(":", 1)[1]
            if mode == "hide":
                self._on_coach_hide()
            else:
                self._on_coach_mode(mode)
            return
        handlers = {"mic": self._on_mic_toggled, "share": self._on_share_tab, "mark": self._on_mark,
                    "sound": self._on_sound_settings, "size": self._toggle_size}
        handler = handlers.get(action)
        if handler is not None:
            handler()

    def toggle_captions(self, kind: str) -> None:
        """Fold or unfold the captions for this kind of call, remember it, and
        redraw from the same state."""
        self._on_captions_folded(kind, not self.captions_folded(kind))
        self.render(self._state)
