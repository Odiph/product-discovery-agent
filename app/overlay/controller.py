"""The loop: window events in, session events out, redraw.

The only place tkinter and `InterviewSession` meet. Kept separate from both so
the window stays a dumb renderer and the session stays a dumb supervisor --
and so the whole state machine below can be driven in a test by calling its
methods, with a fake window and a fake session.
"""

from __future__ import annotations

import logging
import queue
import time
from dataclasses import replace
from pathlib import Path
from typing import Any, Callable, Optional, Sequence

from app import project_meta
from app.control import (
    COACH_MODE_MUTED,
    COACH_MODE_OFF,
    COACH_MODE_ON,
    COMMAND_COACH_HIDE,
    COMMAND_COACH_MUTE,
    COMMAND_COACH_OFF,
    COMMAND_COACH_ON,
    COMMAND_COACH_UNMUTE,
    COMMAND_MARK,
    COMMAND_SURVEY_ASKED,
    COMMAND_SURVEY_SKIP,
    COMMAND_SURVEY_UNSKIP,
)
from app.overlay import links, new_project
from app.overlay.coach_memory import DEFAULT_START, KIND_PROJECT, KIND_UNFILED
from app.overlay.debrief_prompt import debrief_prompt
from app.overlay.model import (
    COPIED_TEXT, STATE_CALL_DONE, STATE_IDLE, STATE_NEW_PROJECT, STATE_PICKING, STATE_RECORDING,
    STATE_STOPPING, OverlayState,
)
from app.overlay.picker_model import PickerRow, prettify
from app.overlay.picker_prefs import CALL_INTERVIEW, CALL_TRANSCRIPT, CALL_TYPES, default_selection
from app.overlay.session import SessionEvent
from app.overlay.stream_alert import ALERT_TITLE, stream_alert
from app.session import move as move_mod

logger = logging.getLogger(__name__)

# How often the queue is drained and the clock advanced. 250ms is under the
# threshold where a suggestion feels delayed, and far above the rate at which
# redrawing costs anything -- the window is a dozen labels.
POLL_INTERVAL_MS = 250


class _DefaultCoachMemory:
    """The defaults, with nothing saved (no settings file wired)."""

    def __init__(self) -> None:
        self._modes = dict(DEFAULT_START)

    def start_mode(self, kind: str) -> str:
        return self._modes.get(kind, "on")

    def remember(self, kind: str, mode: str) -> None:
        self._modes[kind] = mode


class _MemoryPrefs:
    """The picker's choices for this run only (no prefs file wired)."""

    def __init__(self) -> None:
        self._last: "Optional[str]" = None
        self._types: "dict[str, str]" = {}

    def last_project(self) -> "Optional[str]":
        return self._last

    def call_type(self, project: str) -> str:
        return self._types.get(project, CALL_INTERVIEW)

    def remember(self, project: str, call_type: str) -> None:
        self._last = project
        if call_type in CALL_TYPES:
            self._types = {**self._types, project: call_type}


class OverlayController:
    """Owns the `OverlayState` and is the only thing allowed to change it."""

    def __init__(
        self,
        *,
        window: Any,
        list_rows: "Callable[[bool], Sequence[PickerRow]]",
        start_session: "Callable[..., Any]",
        clock: "Callable[[], float]" = time.monotonic,
        coach_memory: "Optional[Any]" = None,
        prefs: "Optional[Any]" = None,
        create_project: "Callable[[str, str], str]" = new_project.create_project,
        has_coach_material: "Callable[[str], bool]" = project_meta.has_coach_material,
        open_url: "Callable[[str], object]" = links.open_url,
        move_call: "Callable[[Path, str], Path]" = move_mod.move_call,
        notify: "Callable[[str, str], None]" = lambda _title, _message: None,
    ) -> None:
        self._window = window
        # A tray notification (`Tray.notify`), for the one failure worth
        # interrupting for: the transcript lost mid-call (`stream_alert.py`).
        self._notify = notify
        self._stream_lost = False
        self._move_call = move_call
        # The call-done card the picker was opened from by "File under ›";
        # `None` when the picker is the ordinary NEW CALL one.
        self._filing_card: "Optional[OverlayState]" = None
        self._open_url = open_url
        # How the coach was last left, per kind (app/overlay/coach_memory.py).
        # None: the defaults, remembered for this run only.
        self._coach_memory = coach_memory if coach_memory is not None else _DefaultCoachMemory()
        # The picker's last project and each project's call type
        # (app/overlay/picker_prefs.py). None: this run only.
        self._prefs = prefs if prefs is not None else _MemoryPrefs()
        self._create_project = create_project
        self._has_coach_material = has_coach_material
        self._kind: "Optional[str]" = None
        self._remember_reports = True
        self._list_rows = list_rows
        self._start_session = start_session
        self._clock = clock
        # What the picker shows. Only meaningful while picking or on the
        # new-project form; re-read on every record press.
        self._rows: "tuple[PickerRow, ...]" = ()
        self._selected: "Optional[str]" = None
        self._call_type = CALL_INTERVIEW
        self._show_demos = False
        self._events: "queue.Queue[SessionEvent]" = queue.Queue()
        self._session: "Optional[Any]" = None
        self._started_at: "Optional[float]" = None
        # Work handed in from other threads (the tray icon, the second-launch
        # listener), run at the top of `poll` on the Tk thread.
        self._posted: "queue.Queue[Callable[[], None]]" = queue.Queue()
        self._quitting = False
        self._close_pending: "Optional[Callable[[], None]]" = None
        # The close the tray's Quit will run if the operator confirms.
        self._confirm_close: "Optional[Callable[[], None]]" = None
        self._closed = False
        # The question the last `asked ›` named: a refusal report does not
        # name it, and its note is about that question only.
        self._last_marked_id: "Optional[str]" = None
        # The call under way, for the call-done card: project path, its label
        # as the picker showed it, and whether a script could be covered.
        self._call_project: "Optional[str]" = None
        self._call_label: "Optional[str]" = None
        self._call_scripted = False
        self.state = OverlayState()

    # --- the NEW CALL picker (UX redesign phase 1) -------------------------

    def on_record_pressed(self) -> None:
        """Opens the picker on the last project used, with its call type.

        Reads the rows HERE rather than at construction, so a project
        authored while the overlay sat idle appears without a restart. The
        overlay is meant to live on the desktop all day."""
        self._filing_card = None
        if not self._reload_rows(keep=None):
            return
        self._render(self.state.picking())

    def on_row_selected(self, path: str) -> None:
        """Selects a row and brings its remembered call type. Never starts:
        starting is the held button. A group row (a parent that holds no
        calls itself) is not selectable."""
        if path not in self._selectable():
            return
        self._select(path)
        self._show_picker()

    def on_call_type_selected(self, call_type: str) -> None:
        """The Interview / Just transcript switch, on every row the unfiled
        bucket included (the owner, 2026-12-15: a plain transcription needs
        no project; `_unfiled` is a real node, so Claude Code's
        `get_transcript` reads it like any other)."""
        if call_type not in CALL_TYPES:
            return
        self._call_type = call_type
        self._show_picker()

    def on_show_demos_toggled(self) -> None:
        self._show_demos = not self._show_demos
        if self._reload_rows(keep=self._selected):
            self._render(self.state.picking())

    def on_start_held(self) -> None:
        """The held ● HOLD TO START: the selected project, as the selected
        call type. Remembered only once the start went through."""
        project = self._selected
        if self.state.phase != STATE_PICKING or project is None or self._filing_card is not None:
            return
        call_type = self._call_type
        if self.start_project(project, call_type=call_type):
            self._prefs.remember(project, call_type)

    def on_picker_cancelled(self) -> None:
        """Backing out of the picker returns to idle and forgets everything
        chosen (`OverlayState.cancelled`). In file mode it goes back to the
        call-done card it came from, unchanged."""
        card, self._filing_card = self._filing_card, None
        self._render(card if card is not None else self.state.cancelled())

    def on_new_project_requested(self) -> None:
        self._render(self.state.new_project())

    def on_new_project_submitted(self, name: str, outcome: str) -> None:
        """Creates the project and returns to the picker with it selected.
        A refused name keeps the form open with the reason, so nothing typed
        is lost."""
        try:
            path = self._create_project(name, outcome)
        except ValueError as exc:
            # `create_project` raises ValueError with the text to show.
            self._render(self.state.new_project_failed(str(exc)))
            return
        except OSError as exc:
            logger.warning("creating a project failed error_type=%s", type(exc).__name__)
            self._render(self.state.new_project_failed(f"could not create the project: {type(exc).__name__}"))
            return
        if not self._reload_rows(keep=path):
            return
        self._render(self.state.picking())

    def on_new_project_cancelled(self) -> None:
        self._render(self.state.picking())

    def _selectable(self) -> "list[str]":
        return [row.path for row in self._rows if not row.is_group]

    def _select(self, path: "Optional[str]") -> None:
        self._selected = path
        self._call_type = self._prefs.call_type(path) if path is not None else CALL_INTERVIEW

    def _reload_rows(self, *, keep: "Optional[str]") -> bool:
        """Re-lists the rows and selects `keep` when it is still there, else
        the default. False (and an error on screen) when the tree cannot be
        read: an unreadable tree must not kill the overlay."""
        try:
            self._rows = tuple(self._list_rows(self._show_demos))
        except Exception as exc:  # noqa: BLE001
            logger.warning("listing projects failed error_type=%s", type(exc).__name__)
            self._render(self.state.failed("could not read the project list"))
            return False
        if keep is not None and keep in self._selectable():
            self._select(keep)
        else:
            self._select(default_selection(self._rows, self._prefs.last_project()))
        self._set_picker()
        return True

    def _set_picker(self) -> None:
        if self._filing_card is None:
            self._window.set_picker(self._rows, self._selected, self._call_type, show_demos=self._show_demos)
        else:
            self._window.set_picker(self._rows, self._selected, self._call_type,
                                    show_demos=self._show_demos, mode="file")

    def _show_picker(self) -> None:
        self._set_picker()
        self._render(self.state.picking())

    # --- the call-done card (UX redesign phase 3) --------------------------

    def on_copy_debrief(self) -> None:
        """Copies the request to debrief this call, for Claude Code."""
        state = self.state
        if state.phase != STATE_CALL_DONE or state.done_project is None or state.done_session_dir is None:
            return
        try:
            self._window.copy_to_clipboard(debrief_prompt(state.done_project, state.done_session_dir))
        except Exception as exc:  # noqa: BLE001 -- a clipboard failure must not take the card down
            logger.warning("copying the debrief command failed error_type=%s", type(exc).__name__)
            self._render(state.with_done_note("could not copy: the clipboard is busy, try again"))
            return
        self._render(state.with_done_note(COPIED_TEXT))

    def on_file_under(self) -> None:
        """The project list in file mode, on the call's current project."""
        if self.state.phase != STATE_CALL_DONE:
            return
        card = self.state
        self._filing_card = card
        if not self._reload_rows(keep=card.done_project):
            self._filing_card = None
            self._render(card.with_done_note("could not read the project list"))
            return
        self._render(card.picking())

    def on_file_here(self) -> None:
        """Moves the call to the selected project and returns to the card,
        which then names the new project, or says why it did not move."""
        card, self._filing_card = self._filing_card, None
        if card is None:
            return
        target = self._selected
        if target is None or target == card.done_project or card.done_session_dir is None:
            self._render(card)
            return
        try:
            moved = self._move_call(Path(card.done_session_dir), target)
        except move_mod.MoveRefused as exc:
            self._render(card.with_done_note(str(exc)))
            return
        except Exception as exc:  # noqa: BLE001 -- the card must survive any failure
            logger.warning("moving the call failed error_type=%s", type(exc).__name__)
            self._render(card.with_done_note(f"could not move the call: {type(exc).__name__}"))
            return
        self._render(replace(card, done_project=target, done_label=self._label_of(target),
                             done_session_dir=str(moved), done_note=None))

    def on_card_new_call(self) -> None:
        if self.state.phase == STATE_CALL_DONE:
            self.on_record_pressed()

    def on_card_close(self) -> None:
        if self.state.phase == STATE_CALL_DONE:
            self._render(OverlayState())

    # --- starting a call ---------------------------------------------------

    def start_project(self, project: str, *, call_type: str = CALL_INTERVIEW, loopback_only: bool = False) -> bool:
        """The one path that starts a recording. True when it started.

        Decided ONCE, here, and passed to both the child and the state: two
        independent derivations of one fact -- one for the command line, one
        for what gets drawn -- is how a panel ends up promising a coach that
        was never started.

        The coach is GENERAL (no brief or survey behind it) for the unfiled
        bucket and for a project with NEITHER file on disk (UX redesign phase
        1: a project made from the overlay starts with nothing). A project
        with one file, or a broken one, stays grounded, so `start` refuses it
        loudly instead of silently downgrading it. Each kind starts the way
        the operator last left it; an unprepared project is a PROJECT."""
        unfiled = project_meta.is_unfiled(project)
        transcript_only = call_type == CALL_TRANSCRIPT
        # "Just transcript" (2026-12-07): no coach at all, so no general
        # coach either -- the unfiled bucket included (2026-12-15).
        general = not transcript_only and (unfiled or not self._coach_material(project))
        coached = not transcript_only
        kind = KIND_UNFILED if unfiled else KIND_PROJECT
        coach_start = self._coach_memory.start_mode(kind)
        try:
            # `loopback_only` is threaded to BOTH the child and the state for
            # the same reason `coached` is.
            self._session = self._start_session(
                project, self._events, coached=coached, loopback_only=loopback_only,
                general_coach=general, coach_start=coach_start, transcript_only=transcript_only,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("starting the interview failed error_type=%s", type(exc).__name__)
            self._render(self.state.failed(f"could not start: {type(exc).__name__}"))
            return False
        self._started_at = self._clock()
        self._kind = kind
        self._call_project = project
        self._call_label = self._label_of(project)
        self._call_scripted = coached and not general
        # A transcript-only call is not "how the operator left the coach":
        # the interview's report of it is not remembered, until the operator
        # moves the coach themselves during this call.
        self._remember_reports = not transcript_only
        self._render(
            self.state.recording(
                project, coached=coached, loopback_only=loopback_only,
                general=general, coach_mode=coach_start, transcript_only=transcript_only,
            )
        )
        return True

    def _label_of(self, project: str) -> str:
        for row in self._rows:
            if row.path == project:
                return row.label
        return prettify(project.rsplit("/", 1)[-1])

    def _done_state(self, message: "Optional[str]", payload: "Optional[dict[str, Any]]") -> "Optional[OverlayState]":
        """The call-done card for a CLEAN stop whose folder is known, else
        `None` (the caller keeps today's idle-with-message state). A failed
        stop is never a card: its message is the only red state."""
        session_dir = (payload or {}).get("session_dir")
        failed = OverlayState(error=message).error_is_failure
        if failed or not isinstance(session_dir, str) or self._call_project is None:
            return None
        state = self.state
        covered = ((state.asked_count, state.total_count)
                   if self._call_scripted and state.total_count > 0 else None)
        return OverlayState.call_done(
            session_dir=session_dir, project=self._call_project,
            label=self._call_label or self._call_project, length_s=state.elapsed_s, covered=covered,
            marks=state.marks_count,
        )

    def _coach_material(self, project: str) -> bool:
        """Whether the project has a brief or survey on disk. A check that
        cannot run counts as prepared: the grounded path then says what is
        wrong, where a silent general coach would hide it."""
        try:
            return bool(self._has_coach_material(project))
        except Exception as exc:  # noqa: BLE001
            logger.warning("checking coach material failed error_type=%s", type(exc).__name__)
            return True

    def on_mic_toggled(self) -> None:
        """Releases or re-opens the microphone mid-interview.

        The state is set from the value we ASKED for, not from a confirmation,
        and that is deliberate: the child acknowledges nothing today, and a
        control that waited for a reply it will never get would sit there
        looking broken. `set_microphone` swallows its own failures and logs
        them, so the panel can disagree with reality only if the pipe is dead
        -- at which point the interview is over anyway.

        Ignored unless recording, like `on_stop_pressed`: there is no
        microphone to release from the picker."""
        if self.state.phase != STATE_RECORDING:
            return
        enabled = not self.state.mic_on
        session = self._session
        if session is not None:
            session.set_microphone(enabled)
        self._render(self.state.with_microphone(enabled))

    def on_share_tab(self) -> None:
        """Opens the interview's share page (2026-12-07), where the user shares
        the call's tab so stills of it are kept. Ignored unless the panel
        offers it: before the server is up there is no page to open."""
        if not self.state.can_share_tab:
            return
        session = self._session
        url = getattr(session, "share_url", None) if session is not None else None
        if url is not None:
            self._open_url(url)

    # --- the coach and script controls (2026-11-25) ------------------------

    def _controls_live(self) -> bool:
        """Recording, with a coach. Every coach and skip control is ignored
        otherwise: an uncoached run has nothing to mute and no script."""
        return self.state.phase == STATE_RECORDING and self.state.shows_coach_controls

    def _send(self, line: str) -> None:
        session = self._session
        if session is not None:
            session.send_command(line)

    def on_card_dismissed(self, key: str) -> None:
        """"They're just quiet" / "Hide" on a problem card: hidden until the
        problem changes (UX redesign phase 2)."""
        self._render(self.state.card_dismissed(key))

    def on_mark(self) -> None:
        """Mark this moment (UX redesign phase 2): any recording, coached or
        not. The count on screen moves only when the interview reports it."""
        if self.state.phase != STATE_RECORDING:
            return
        self._send(COMMAND_MARK)

    def on_coach_mode(self, mode: str) -> None:
        """`on`, `muted` or `off`. Optimistic, then corrected by the
        interview's `[coach-state]` report, like the microphone."""
        if not self._controls_live() or mode == self.state.coach_mode:
            return
        self._remember_reports = True
        if mode == COACH_MODE_OFF:
            line = COMMAND_COACH_OFF
        elif mode == COACH_MODE_MUTED:
            line = COMMAND_COACH_MUTE
        elif mode == COACH_MODE_ON:
            line = COMMAND_COACH_ON if self.state.coach_mode == COACH_MODE_OFF else COMMAND_COACH_UNMUTE
        else:
            return
        self._send(line)
        self._render(self.state.with_coach_mode(mode))

    def on_coach_hide(self) -> None:
        if not self._controls_live():
            return
        self._send(COMMAND_COACH_HIDE)
        self._render(self.state.coach_hidden())

    def on_skip(self) -> None:
        """Skips the question ON SCREEN, by its id, so a coverage change that
        lands mid-click cannot make the skip hit a different question."""
        question_id = self.state.next_question_id
        if not self._controls_live() or question_id is None:
            return
        self._send(f"{COMMAND_SURVEY_SKIP} {question_id}")
        self._render(self.state.skipped(question_id))

    def on_undo_skip(self) -> None:
        question_id = self.state.undo_question_id
        if not self._controls_live() or question_id is None:
            return
        self._send(f"{COMMAND_SURVEY_UNSKIP} {question_id}")
        self._render(self.state.undo_used())

    def on_mark_asked(self) -> None:
        """`asked ›`, coach off (and after it, until the question on screen
        moves on): marks the question ON SCREEN asked, by its id. No
        optimistic change: the interview re-broadcasts the survey from what it
        recorded, and the panel moves on from that; a refusal comes back as a
        report, and only that shows a note."""
        question_id = self.state.next_question_id
        if not self._controls_live() or not self.state.can_mark_asked or question_id is None:
            return
        # What a refusal report will be about (the report does not name it).
        self._last_marked_id = question_id
        self._send(f"{COMMAND_SURVEY_ASKED} {question_id}")

    def on_stop_pressed(self) -> None:
        """Renders `stopping` BEFORE asking the session to stop.

        `stop()` blocks for as long as the clean shutdown takes -- up to
        twenty seconds while two capture threads, two STT workers and a
        server come down. Without this the button would simply stop
        responding, and the operator would press it again."""
        if self.state.phase != STATE_RECORDING:
            return
        self._render(self.state.stopping())
        session, self._session = self._session, None
        if session is not None:
            try:
                session.stop()
            except Exception as exc:  # noqa: BLE001 -- the overlay must never stay "stopping" forever
                logger.warning("stopping the interview failed error_type=%s", type(exc).__name__)
                # `stop` normally queues `exited` itself; when it raised, nothing
                # will, and the overlay (and a pending Quit) would wait forever.
                self._events.put(SessionEvent(
                    kind="exited",
                    message=f"could not stop the interview cleanly ({type(exc).__name__}) -- check the transcript's tail",
                ))

    # --- the tray -----------------------------------------------------------

    def post(self, action: "Callable[[], None]") -> None:
        """Thread-safe: queue `action` to run on the Tk thread at the next
        `poll`. Every tkinter call must happen on the thread that made the
        window, and the tray and the second-launch listener have their own."""
        self._posted.put(action)

    def on_show_requested(self) -> None:
        """The tray icon or a second launch: bring the overlay forward. When
        idle with nothing to say, open straight at the project list (the
        user, 2026-11-25: "tray just opens the project picker"). An error on
        screen is KEPT -- it is the one message saying why the last interview
        died -- and the list is one click away. Mid-pick or mid-interview,
        only bring the window forward."""
        self._window.show()
        if self.state.phase == STATE_IDLE and not self.state.error_is_failure:
            # "closed" is how a clean stop reports itself, not an error.
            self.on_record_pressed()

    def on_new_call_requested(self) -> None:
        """The tray's "New call": the picker, whatever the idle panel was
        saying (a kept error is one Open away). Mid-pick it re-reads the rows
        and keeps the operator's selection and switch; on the new-project
        form and mid-call it only brings the window forward, so nothing typed
        is dropped and a call is never left from the tray this way."""
        self._window.show()
        if self.state.phase in (STATE_IDLE, STATE_CALL_DONE) or self._filing_card is not None:
            self.on_record_pressed()
        elif self.state.phase == STATE_PICKING:
            selected, call_type = self._selected, self._call_type
            if self._reload_rows(keep=selected):
                if self._selected == selected:
                    self._call_type = call_type
                self._show_picker()

    def on_hide_requested(self) -> None:
        """Escape while idle or picking hides to the tray. A live interview is
        never hidden: the operator must always see that it is recording."""
        if self.state.phase in (STATE_IDLE, STATE_PICKING, STATE_NEW_PROJECT, STATE_CALL_DONE):
            # On the call-done card Escape hides and KEEPS the card: it is a
            # reflex key, and the card holds the only copy of the debrief
            # command (review 2026-12-15). The tray's Open brings it back.
            self._window.hide()

    def on_quit_requested(self, close: "Callable[[], None]") -> None:
        """Quit at once: Ctrl+Escape, a confirmed tray Quit, or the no-tray
        fallback. (The tray's own Quit asks first mid-recording, through
        `on_tray_quit_requested`.) A live interview is stopped
        cleanly first -- `on_stop_pressed` returns once the child is closed --
        and a stop already under way is never asked for twice."""
        if self._quitting:
            return
        self._quitting = True
        if self.state.phase == STATE_RECORDING:
            # Returns once the child is closed (`InterviewSession.stop` blocks).
            self.on_stop_pressed()
        if self.state.phase == STATE_STOPPING and self._events.empty():
            # The interview's exit has not arrived yet. Never release the
            # window (and with it the single-instance mutex) while it may
            # still be live: close when its `exited` event is applied, in poll.
            self._close_pending = close
            return
        self._close(close)

    def on_tray_quit_requested(self, close: "Callable[[], None]") -> None:
        """The tray's Quit. Mid-recording it ASKS, on the overlay brought to
        the front, and the recording carries on until the operator answers:
        a menu item one slip away from "Open" must not end an interview
        unseen (the user, 2026-11-27). Otherwise it quits as before.

        A SECOND tray Quit while the question is open is the answer "yes"
        (2026-12-17: the question was asked in a window that had drifted off
        screen, and Quit was clicked again and again to no effect). It takes
        the same path as the yes button, with the close it was asked with."""
        if self.state.phase != STATE_RECORDING:
            self.on_quit_requested(close)
            return
        self._window.show()
        if self.state.quit_confirming and self._confirm_close is not None:
            self.on_quit_confirmed()
            return
        self._confirm_close = close
        self._render(self.state.asking_to_quit())

    def on_quit_confirmed(self) -> None:
        close, self._confirm_close = self._confirm_close, None
        if close is None or not self.state.quit_confirming:
            return  # the question is gone (the interview ended, or was stopped)
        self.on_quit_requested(close)

    def on_quit_cancelled(self) -> None:
        self._confirm_close = None
        if self.state.quit_confirming:
            self._render(self.state.quit_declined())

    def _close(self, close: "Callable[[], None]") -> None:
        self._closed = True
        close()

    # --- the tick ---------------------------------------------------------

    def poll(self) -> None:
        """Drains every queued event, then advances the clock. Called on a
        timer from the tkinter main loop."""
        if self._closed:
            return
        while True:
            try:
                action = self._posted.get_nowait()
            except queue.Empty:
                break
            try:
                action()
            except Exception as exc:  # noqa: BLE001 -- one bad request must not stop the clock
                logger.warning("overlay request failed error_type=%s", type(exc).__name__)
            if self._closed:
                # The window is gone (Quit): rendering it again would only put
                # a false "poll failed" line in the crash log.
                return

        drained = False
        before = self.state
        while True:
            try:
                event = self._events.get_nowait()
            except queue.Empty:
                break
            drained = True
            self._apply(event)
        if drained:
            self._alert_stream()

        if self.state.phase == STATE_RECORDING and self._started_at is not None:
            now_s = self._clock() - self._started_at
            elapsed = int(now_s)
            if elapsed != self.state.elapsed_s:
                self.state = self.state.ticked(elapsed)
                drained = True
            # A refused `asked ›`'s note goes after its time, on this poll's
            # clock: no thread and no timer of its own.
            expired = self.state.asked_note_expired(now_s)
            if expired is not self.state:
                self.state = expired
                drained = True
            # The device follower's switch notice fades the same way, and its
            # "say something" prompt appears on this clock.
            device_expired = self.state.device_notice_expired(now_s)
            if device_expired is not self.state:
                self.state = device_expired
                drained = True

        # Only a CHANGED state is drawn: `levels` arrives four times a second,
        # and a redraw rebuilds every widget, under a drag too (review, 2026-12-17).
        if drained and self.state != before:
            self._window.render(self.state)
        if self._close_pending is not None and self.state.phase not in (STATE_RECORDING, STATE_STOPPING):
            close, self._close_pending = self._close_pending, None
            self._close(close)

    def _apply(self, event: SessionEvent) -> None:
        if event.kind == "wire" and event.payload is not None:
            self.state = self.state.applied(event.payload)
            return
        if event.kind == "microphone" and event.payload is not None:
            # AUTHORITATIVE, and it overrides the optimistic value set when the
            # control was clicked. That optimism is deliberate -- a control
            # that waits for a round trip before moving reads as broken -- but
            # it must be correctable, or a device that failed to re-open leaves
            # the panel reading "MIC ON" over a closed microphone.
            self.state = self.state.with_microphone(bool(event.payload["enabled"]))
            return
        if event.kind == "marks" and event.payload is not None:
            self.state = self.state.with_marks(int(event.payload["count"]))
            return
        if event.kind == "device" and event.payload is not None:
            self.state = self.state.with_device_report(event.payload, self._recording_s())
            return
        if event.kind == "coach" and event.payload is not None:
            # AUTHORITATIVE, like the microphone report above. And remembered:
            # the next recording of this kind starts the way this one was LEFT
            # (what the interview reached, never what was clicked).
            mode = str(event.payload["mode"])
            # The hand-mark window too (app/coach/hand_mark.py); a report
            # without it (an older test fake) leaves the overlay's own guess.
            hand_mark = event.payload.get("hand_mark")
            self.state = self.state.with_coach_mode(
                mode, hand_mark=None if hand_mark is None else bool(hand_mark)
            )
            # A refused `asked ›` (2026-11-30): the report says why, and the
            # note is shown from now, for `ASKED_NOTE_VISIBLE_S`.
            refused = event.payload.get("refused")
            if refused is not None:
                self.state = self.state.with_asked_note(
                    str(refused), now_s=self._recording_s(), question_id=self._last_marked_id)
            if self._kind is not None and self._remember_reports:
                try:
                    self._coach_memory.remember(self._kind, mode)
                except Exception as exc:  # noqa: BLE001 -- a convenience must never stop the overlay
                    logger.warning("remembering the coach mode failed error_type=%s", type(exc).__name__)
            return
        if event.kind == "started":
            return
        if event.kind == "failed":
            # A failed WIRE connection is not a failed interview -- the
            # recording is still running and still writing the transcript.
            # Only leave the recording state if we were never in it.
            if self.state.phase in (STATE_RECORDING, STATE_STOPPING):
                logger.warning("overlay lost its display: %s", event.message)
                return
            self.state = self.state.failed(event.message or "the interview failed")
            return
        if event.kind == "exited":
            done = self._done_state(event.message, event.payload)
            self._started_at = None
            self._session = None
            self._confirm_close = None  # any question about quitting is moot now
            self._call_project = None
            self.state = done if done is not None else OverlayState(error=event.message)

    def _alert_stream(self) -> None:
        """Notifies once when the transcript is lost mid-recording, once when
        it is back. A notification that fails is logged, never raised."""
        self._stream_lost, text = stream_alert(self._stream_lost, self.state)
        if text is None:
            return
        try:
            self._notify(ALERT_TITLE, text)
        except Exception as exc:  # noqa: BLE001 -- an alert must never stop the overlay
            logger.warning("tray notification failed error_type=%s", type(exc).__name__)

    def _recording_s(self) -> float:
        """Seconds since the recording started, on the controller's clock."""
        if self._started_at is None:
            return 0.0
        return self._clock() - self._started_at

    def _render(self, state: OverlayState) -> None:
        self.state = state
        self._window.render(state)

    # --- driving the tkinter loop ----------------------------------------

    def attach(self, root: Any) -> None:
        """Schedules `poll` on tkinter's own timer. Uses `after` rather than a
        thread because every tkinter call must happen on the thread that
        created the window."""

        def _tick() -> None:
            try:
                self.poll()
            except Exception as exc:  # noqa: BLE001 -- one bad frame must not stop the clock
                logger.warning("overlay poll failed error_type=%s", type(exc).__name__)
            root.after(POLL_INTERVAL_MS, _tick)

        root.after(POLL_INTERVAL_MS, _tick)
