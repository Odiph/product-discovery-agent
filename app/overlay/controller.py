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
    COMMAND_SURVEY_ASKED,
    COMMAND_SURVEY_SKIP,
    COMMAND_SURVEY_UNSKIP,
)
from app.overlay.coach_memory import DEFAULT_START, KIND_PROJECT, KIND_UNFILED
from app.overlay.model import STATE_IDLE, STATE_PICKING, STATE_RECORDING, STATE_STOPPING, OverlayState
from app.overlay.session import CLEAN_EXIT_MESSAGE, SessionEvent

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


class OverlayController:
    """Owns the `OverlayState` and is the only thing allowed to change it."""

    def __init__(
        self,
        *,
        window: Any,
        list_projects: "Callable[[], Sequence[str]]",
        start_session: "Callable[..., Any]",
        clock: "Callable[[], float]" = time.monotonic,
        coach_memory: "Optional[Any]" = None,
    ) -> None:
        self._window = window
        # How the coach was last left, per kind (app/overlay/coach_memory.py).
        # None: the defaults, remembered for this run only.
        self._coach_memory = coach_memory if coach_memory is not None else _DefaultCoachMemory()
        self._kind: "Optional[str]" = None
        self._remember_reports = True
        self._list_projects = list_projects
        self._start_session = start_session
        self._clock = clock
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
        self.state = OverlayState()

    # --- window callbacks -------------------------------------------------

    def on_record_pressed(self) -> None:
        """Reads the project list HERE rather than at construction, so a
        project authored while the overlay sat idle appears without a
        restart. The overlay is meant to live on the desktop all day."""
        try:
            projects = list(self._list_projects())
        except Exception as exc:  # noqa: BLE001 -- an unreadable tree must not kill the overlay
            logger.warning("listing projects failed error_type=%s", type(exc).__name__)
            self._render(self.state.failed("could not read the project list"))
            return
        self._window.set_projects(projects)
        self._render(self.state.picking())

    def on_project_chosen(self, project: str, *, loopback_only: bool = False, record_only: bool = False) -> None:
        """`record_only` (2026-11-30, issue #28): the picker's "record only" --
        this recording starts with the coach OFF from its first second,
        whatever the coach was last left as. A choice for THIS call: it does
        not change the remembered start mode (see `_remember_reports`)."""
        # The picker reports a cancel as an empty choice, so both paths land
        # here and there is exactly one place that leaves the picker.
        if not project:
            self._render(self.state.cancelled())
            return
        # Decided ONCE, here, and passed to both the child and the state: the
        # unfiled bucket has no `context/`, so there is no brief and no survey
        # to ground a coach in. Two independent derivations of this -- one for
        # the command line, one for what gets drawn -- is exactly how a
        # panel ends up promising a coach that was never started.
        # Every recording has a coach now (2026-11-27): the unfiled bucket gets
        # a GENERAL one, with no brief or survey, so it can be switched on live.
        # Each kind starts the way the operator last left it.
        general = project_meta.is_unfiled(project)
        coached = True
        kind = KIND_UNFILED if general else KIND_PROJECT
        coach_start = COACH_MODE_OFF if record_only else self._coach_memory.start_mode(kind)
        try:
            # `loopback_only` is threaded to BOTH the child and the state for
            # the same reason `coached` is: two independent derivations of one
            # fact is how a panel ends up describing a recording that is not
            # the one running.
            self._session = self._start_session(
                project, self._events, coached=coached, loopback_only=loopback_only,
                general_coach=general, coach_start=coach_start,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("starting the interview failed error_type=%s", type(exc).__name__)
            self._render(self.state.failed(f"could not start: {type(exc).__name__}"))
            return
        self._started_at = self._clock()
        self._kind = kind
        # A record-only start is not "how the operator left the coach": the
        # interview's report of it is not remembered, until the operator moves
        # the coach themselves during this call.
        self._remember_reports = not record_only
        self._render(
            self.state.recording(
                project, coached=coached, loopback_only=loopback_only,
                general=general, coach_mode=coach_start,
            )
        )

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

    # --- the coach and script controls (2026-11-25) ------------------------

    def _controls_live(self) -> bool:
        """Recording, with a coach. Every coach and skip control is ignored
        otherwise: an uncoached run has nothing to mute and no script."""
        return self.state.phase == STATE_RECORDING and self.state.shows_coach_controls

    def _send(self, line: str) -> None:
        session = self._session
        if session is not None:
            session.send_command(line)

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
        if self.state.phase == STATE_IDLE and self.state.error in (None, CLEAN_EXIT_MESSAGE):
            # "closed" is how a clean stop reports itself, not an error.
            self.on_record_pressed()

    def on_hide_requested(self) -> None:
        """Escape while idle or picking hides to the tray. A live interview is
        never hidden: the operator must always see that it is recording."""
        if self.state.phase in (STATE_IDLE, STATE_PICKING):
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
        unseen (the user, 2026-11-27). Otherwise it quits as before."""
        if self.state.phase != STATE_RECORDING:
            self.on_quit_requested(close)
            return
        self._confirm_close = close
        self._window.show()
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
        while True:
            try:
                event = self._events.get_nowait()
            except queue.Empty:
                break
            drained = True
            self._apply(event)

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

        if drained:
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
            self._started_at = None
            self._session = None
            self._confirm_close = None  # any question about quitting is moot now
            self.state = OverlayState(error=event.message)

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
