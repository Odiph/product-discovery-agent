"""A one-line control channel on the interview's own stdin.

**Why stdin and not the WebSocket.** `app/web/server.py` pins
`ACCEPTED_CLIENT_MESSAGE_TYPES` to exactly `{ping}`, and says so in its own
words: D-01's no-replay rule and the deferred two-way control channel both
depend on that set staying exactly the heartbeat. Adding a control message
there would be an architectural decision about the PHONE protocol, taken in
order to solve a problem the phone does not have -- the operator with the
microphone is at the laptop, and the overlay that needs to command it is
already the parent process holding a pipe to this one.

So the control channel is the pipe that already exists. It needs no port, no
token, no browser, and it is unreachable from the network by construction:
only the process that spawned this one can write to its stdin.

**The protocol is one line per command, and deliberately tiny.** No JSON. The
mic and coach verbs take no argument; the survey verbs take exactly one,
the id of the question the overlay is showing, and the RECEIVER validates it
against the survey (an unknown id is ignored there, never trusted here). A
control channel that can express more than the overlay can ask for is a
surface to get wrong; every verb is pinned in `ALL_COMMANDS`.

The coach and survey verbs (2026-11-25) let the operator hide, mute or turn
off the coach and skip a script question already answered, mid-interview
(the "Live controls" table in docs/GUIDE.md).

**Unknown lines are IGNORED, never fatal.** This reader sits on the same pipe
a human may type into while debugging, and an interview that died because
somebody pressed Enter would be an unusually stupid way to lose a recording.
Every line is logged at debug either way, so a typo is findable.
"""

from __future__ import annotations

import json
import logging
import threading
from typing import Callable, Mapping, Optional, TextIO

from app.capture.devices import DeviceInfo, DeviceOpenError, display_name
from app.capture.input_health import (
    STATUS_HEARING,
    STATUS_LISTENING,
    STATUS_MUTED,
    STATUS_NARROWBAND,
    STATUS_NO_SIGNAL,
    STATUS_QUIET,
    STATUS_DEAD,
    STATUS_STALLED,
    STATUS_UNAVAILABLE,
)

logger = logging.getLogger(__name__)

# The whole vocabulary. Pinned as a set so a test can assert it by equality --
# a control channel that grows by drift is the shape gates 8/18/19 exist to
# prevent, and this one takes instructions from another process.
COMMAND_MIC_ON = "mic on"
COMMAND_MIC_OFF = "mic off"
COMMAND_COACH_HIDE = "coach hide"
COMMAND_COACH_MUTE = "coach mute"
COMMAND_COACH_UNMUTE = "coach unmute"
COMMAND_COACH_OFF = "coach off"
COMMAND_COACH_ON = "coach on"
# Each followed by one space and the question id on screen.
COMMAND_SURVEY_SKIP = "survey skip"
COMMAND_SURVEY_UNSKIP = "survey unskip"
# 2026-11-30 (issue #28): the operator marks the question on screen ASKED, by
# hand, while the coach is off -- the tracker that would have heard it is
# paused. Not a skip: a skip is an answer that came up unasked.
COMMAND_SURVEY_ASKED = "survey asked"
_COACH_COMMANDS = (
    COMMAND_COACH_HIDE, COMMAND_COACH_MUTE, COMMAND_COACH_UNMUTE, COMMAND_COACH_OFF, COMMAND_COACH_ON,
)
_SURVEY_COMMANDS = (COMMAND_SURVEY_SKIP, COMMAND_SURVEY_UNSKIP, COMMAND_SURVEY_ASKED)
# UX redesign phase 2: "Mark this moment". The interview appends to the
# call's `marks.jsonl` and answers with `marks_state_line`.
COMMAND_MARK = "mark"
ALL_COMMANDS = (COMMAND_MIC_ON, COMMAND_MIC_OFF, *_COACH_COMMANDS, *_SURVEY_COMMANDS, COMMAND_MARK)

# What the interview prints after a mark is written: how many the call has.
MARKS_STATE_PREFIX = "[marks]"

# The three states the coach can be in. "muted": it still runs and records
# every suggestion, none is shown. "off": it makes no model calls at all --
# the script tracker pauses too (2026-11-28), so no speech goes to the model.
COACH_MODE_ON = "on"
COACH_MODE_MUTED = "muted"
COACH_MODE_OFF = "off"
COACH_MODES = (COACH_MODE_ON, COACH_MODE_MUTED, COACH_MODE_OFF)

# What the interview prints to report the coach mode it actually reached, the
# coach's counterpart of `MIC_STATE_PREFIX` below and for the same reason.
COACH_STATE_PREFIX = "[coach-state]"
# The word that may follow the mode on that line (2026-11-30, issue #28): the
# coach has left OFF and the question on screen has not moved on since, so
# `asked ›` stays for it (`app/coach/hand_mark.py`).
COACH_STATE_HAND_MARK = "hand-mark"
# The last word of the line the interview prints when it REFUSES an `asked ›`
# (2026-11-30, the user: a refused click must say so). The line restates the
# mode and the window, so the overlay corrects its control in the same step,
# and adds why: the question was already ticked (by the tracker or by hand),
# or the window had closed (the question on screen moved on). The overlay
# shows a short note for each (`app/overlay/model.py`). Printed only in a call
# that was ever off: a never-off call prints no line it did not print before.
COACH_STATE_ASKED_ALREADY = "asked-already"
COACH_STATE_ASKED_CLOSED = "asked-closed"
COACH_STATE_REFUSALS = (COACH_STATE_ASKED_ALREADY, COACH_STATE_ASKED_CLOSED)

# What the interview prints on stdout to report the state it ACTUALLY reached.
#
# The commands above are a request; this is the answer, and the two are not the
# same thing. Without it the overlay showed whatever the operator ASKED for --
# so a device that failed to re-open left the panel reading "MIC ON" over a
# closed microphone, which is precisely the class of lie `UNCOACHED_TEXT` and
# `coach_confirmed` already exist to prevent, in a control shipped hours after
# both.
#
# stdout, because the overlay already drains it and must keep doing so (a full
# pipe blocks the interview). A prefix rather than bare text so a line of
# ordinary output can never be mistaken for a state report.
MIC_STATE_PREFIX = "[mic-state]"


def microphone_state_line(enabled: bool) -> str:
    """The exact line the interview prints, built in ONE place so the writer
    and the parser cannot drift -- the defect that left the coach panel dead
    for a fortnight was two spellings of one wire key."""
    return f"{MIC_STATE_PREFIX} {'on' if enabled else 'off'}"


def marks_state_line(count: int) -> str:
    """The line the interview prints after writing a mark."""
    return f"{MARKS_STATE_PREFIX} {int(count)}"


def parse_marks_state(line: str) -> "Optional[int]":
    """The reported mark count, or `None` for any line that is not one."""
    text = line.strip()
    if not text.startswith(MARKS_STATE_PREFIX):
        return None
    value = text[len(MARKS_STATE_PREFIX):].strip()
    return int(value) if value.isdigit() else None


def parse_microphone_state(line: str) -> "Optional[bool]":
    """The reported state, or `None` for any line that is not one.

    Returns `None` rather than raising: this reads EVERY line the interview
    prints, most of which are ordinary output."""
    text = line.strip()
    if not text.startswith(MIC_STATE_PREFIX):
        return None
    value = text[len(MIC_STATE_PREFIX):].strip().lower()
    if value == "on":
        return True
    if value == "off":
        return False
    return None


def coach_state_line(mode: str, *, hand_mark: bool = False, refused: "Optional[str]" = None) -> str:
    """The exact line the interview prints for the coach mode it reached.

    `hand_mark` (2026-11-30, issue #28): whether the operator may still mark
    the question on screen asked by hand (`app/coach/hand_mark.py`). Off always
    may, so its line never carries the word; on or muted carry it only while
    the question on screen has not moved on since the coach left off.

    `refused`: one of `COACH_STATE_REFUSALS`, when this line answers an
    `asked ›` the interview refused. Always the last word."""
    if mode not in COACH_MODES:
        raise ValueError(f"unknown coach mode {mode!r}")
    if refused is not None and refused not in COACH_STATE_REFUSALS:
        raise ValueError(f"unknown refusal {refused!r}")
    words = [COACH_STATE_PREFIX, mode]
    if hand_mark and mode != COACH_MODE_OFF:
        words.append(COACH_STATE_HAND_MARK)
    if refused is not None:
        words.append(refused)
    return " ".join(words)


def _parse_coach_line(line: str) -> "Optional[tuple[str, bool, Optional[str]]]":
    """(mode, hand mark allowed, refusal or None), or `None` for any line that
    is not exactly one: `<prefix> <mode> [hand-mark] [<refusal>]`, in that order."""
    text = line.strip()
    if not text.startswith(COACH_STATE_PREFIX):
        return None
    words = text[len(COACH_STATE_PREFIX):].lower().split()
    if not words or words[0] not in COACH_MODES:
        return None
    mode, rest = words[0], words[1:]
    refused = None
    if rest and rest[-1] in COACH_STATE_REFUSALS:
        refused, rest = rest[-1], rest[:-1]
    if rest == [COACH_STATE_HAND_MARK]:
        return mode, True, refused
    if rest:
        return None
    return mode, mode == COACH_MODE_OFF, refused


def parse_coach_report(line: str) -> "Optional[tuple[str, bool]]":
    """(the reported coach mode, whether a hand mark is allowed), or `None`
    for any line that is not exactly one. Off always allows a hand mark."""
    parsed = _parse_coach_line(line)
    return parsed[:2] if parsed is not None else None


def parse_coach_refusal(line: str) -> "Optional[str]":
    """The refusal a `[coach-state]` line carries (`COACH_STATE_REFUSALS`), or
    `None`: for a line with none, and for any line that is not exactly one."""
    parsed = _parse_coach_line(line)
    return parsed[2] if parsed is not None else None


def parse_coach_state(line: str) -> "Optional[str]":
    """The reported coach mode, or `None` for any line that is not one."""
    report = parse_coach_report(line)
    return report[0] if report is not None else None


# What the device follower prints per capture side (2026-11-30, device-follow
# engine): the device it is on, whether it follows Windows or is pinned, how
# its input looks (`app/capture/input_health.py` STATUS_*), and the reason for
# the last switch. Device names hold spaces and anything else, so unlike the
# lines above the payload is JSON (ASCII-escaped, so one line on any console).
DEVICE_STATE_PREFIX = "[device-state]"
DEVICE_SIDES = ("mic", "call")
DEVICE_MODES = ("system", "pinned")
DEVICE_STATUSES = (
    STATUS_LISTENING, STATUS_HEARING, STATUS_STALLED, STATUS_NO_SIGNAL, STATUS_MUTED,
    STATUS_QUIET, STATUS_NARROWBAND, STATUS_UNAVAILABLE, STATUS_DEAD,
)
# Optional keys, present only when set: `clash_with` (the headset output whose
# hands-free mic was refused, reason `clash-kept`) and `failed` (the device a
# switch could not reach; `reason` then says why).
_DEVICE_OPTIONAL = ("clash_with", "failed")


def _valid_device_state(payload: "Mapping[str, object]") -> "Optional[dict]":
    def text_or_none(value: object) -> bool:
        return value is None or isinstance(value, str)

    try:
        checks = (
            payload["side"] in DEVICE_SIDES,
            payload["mode"] in DEVICE_MODES,
            payload["status"] in DEVICE_STATUSES,
            text_or_none(payload["device"]),
            text_or_none(payload["reason"]),
            isinstance(payload["switched"], bool),
        )
    except (KeyError, TypeError):
        return None
    if not all(checks):
        return None
    result = {key: payload[key] for key in ("side", "device", "mode", "status", "reason", "switched")}
    for key in _DEVICE_OPTIONAL:
        if key in payload:
            if not text_or_none(payload[key]):
                return None
            result[key] = payload[key]
    return result


def device_state_line(payload: "Mapping[str, object]") -> str:
    """The exact `[device-state]` line, refusing a payload the parser would
    reject: a writer that can say what no reader accepts is a silent overlay."""
    valid = _valid_device_state(payload)
    if valid is None:
        raise ValueError(f"not a device state: {dict(payload)!r}")
    return f"{DEVICE_STATE_PREFIX} {json.dumps(valid, separators=(',', ':'))}"


def parse_device_state(line: str) -> "Optional[dict]":
    """The reported side state, or `None` for any line that is not exactly one
    (keys beyond the known ones are dropped, so a newer writer still parses)."""
    text = line.strip()
    if not text.startswith(DEVICE_STATE_PREFIX + " "):
        return None
    try:
        payload = json.loads(text[len(DEVICE_STATE_PREFIX):])
    except ValueError:
        return None
    if not isinstance(payload, dict):
        return None
    return _valid_device_state(payload)


class MicrophoneState:
    """What the microphone is ACTUALLY doing, as distinct from what was asked.

    Exists because the first cut computed the failure report as `not enabled`
    -- the opposite of the request -- which is only right if the previous state
    was the opposite, and that is a guess. Ask twice for `on`, fail the second
    time, and it would report `off` over an open device.

    So the state is tracked and only moves when an attempt SUCCEEDED. The
    reported value is then a fact rather than an inference, and the failure
    path stops depending on the caller having been in the state it assumed."""

    def __init__(self, *, on: bool) -> None:
        self._on = on

    @property
    def is_on(self) -> bool:
        return self._on

    def record(self, enabled: bool) -> None:
        """Call ONLY after the device really moved. Never in an except block:
        that is the whole point of the class."""
        self._on = enabled


class ControlChannel:
    """Reads commands off a text stream on a daemon thread.

    Takes the stream and the handler as parameters rather than reaching for
    `sys.stdin` itself, for the same reason every loader in this project takes
    its directory: it makes the whole thing testable with a `StringIO` and no
    subprocess."""

    def __init__(
        self,
        stream: "TextIO",
        *,
        on_microphone: "Callable[[bool], None]",
        on_coach: "Optional[Callable[[str], None]]" = None,
        on_survey: "Optional[Callable[[str, str], None]]" = None,
        on_mark: "Optional[Callable[[], None]]" = None,
    ) -> None:
        """`on_coach` gets the verb's last word (`hide`, `mute`, `unmute`,
        `off`, `on`); `on_survey` gets (`skip`, `unskip` or `asked`, question id).
        Either left `None` makes its verbs ignored lines, like any unknown one:
        an interview with no coach has nothing to apply them to."""
        self._stream = stream
        self._on_microphone = on_microphone
        self._on_coach = on_coach
        self._on_survey = on_survey
        self._on_mark = on_mark
        self._thread: "Optional[threading.Thread]" = None
        self._stop = threading.Event()
        # Set when the OTHER side closed the stream (end of input, or a broken
        # pipe), never by `stop()`. Under the overlay that means the overlay is
        # gone, and `start --stop-when-overlay-exits` ends the interview
        # cleanly instead of recording with no window (2026-11-28).
        self.closed = threading.Event()

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="control-channel", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        """Sets the flag and returns. It does NOT join the thread.

        A blocking `readline()` on a pipe nobody will write to again does not
        return, so joining here would add up to five seconds to every
        shutdown -- and the shutdown is the part of this program with the worst
        track record. The thread is a daemon reading a pipe that is about to
        close; leaving it is correct."""
        self._stop.set()

    def _run(self) -> None:
        try:
            for raw_line in self._stream:
                if self._stop.is_set():
                    return
                try:
                    self.handle(raw_line)
                except Exception as exc:  # noqa: BLE001 -- one failed command (a full disk) is not "the overlay is gone"
                    logger.warning("control command failed error_type=%s", type(exc).__name__)
        except Exception as exc:  # noqa: BLE001 -- a broken pipe never ends the interview by itself
            logger.debug("control channel closed error_type=%s", type(exc).__name__)
        if not self._stop.is_set():
            self.closed.set()

    def handle(self, raw_line: str) -> bool:
        """Applies one line. Returns whether it was a command we know.

        Public and synchronous so the whole protocol can be tested without a
        thread: the threading above is delivery, and this is the behaviour."""
        words = raw_line.split()
        line = " ".join(words).lower()
        if not line:
            return False
        if line == COMMAND_MIC_ON:
            logger.info("control: microphone on")
            self._on_microphone(True)
            return True
        if line == COMMAND_MIC_OFF:
            logger.info("control: microphone off")
            self._on_microphone(False)
            return True
        if line == COMMAND_MARK and self._on_mark is not None:
            logger.info("control: mark")
            self._on_mark()
            return True
        if line in _COACH_COMMANDS and self._on_coach is not None:
            action = words[-1].lower()
            logger.info("control: coach %s", action)
            self._on_coach(action)
            return True
        # Exactly three words: the verb pair and one id. The id keeps its case,
        # because survey ids are matched exactly by the receiver.
        if len(words) == 3 and self._on_survey is not None:
            verb = " ".join(words[:2]).lower()
            if verb in _SURVEY_COMMANDS:
                action = words[1].lower()
                logger.info("control: survey %s", action)
                self._on_survey(action, words[2])
                return True
        logger.debug("control: ignoring unrecognised line %r", line[:40])
        return False


# The `reason` on a `microphone` off event the operator did not ask for: the
# interviewer's capture thread stopped on its own.
CAPTURE_STOPPED_REASON = "capture-stopped"

# With the device follower running (2026-11-30, device-follow engine), a toggle
# and a device switch never interleave: the toggle takes the follower's
# `switch_lock` for its whole open or release. It waits at most this long for
# a switch in progress (a PortAudio reload is bounded at 10 s), then REFUSES,
# never blocks the control channel for good.
SWITCH_LOCK_TIMEOUT_S = 5.0
# A refused toggle's `microphone` event: `error_type` is set (so
# `app/session/mic_skew.py` never reads it as the microphone moving) and
# `reason` says why. Busy: a switch held the lock past the timeout. Hung: a
# PortAudio reload outlived its own timeout and nothing may open a stream.
TOGGLE_REFUSED = "Refused"
TOGGLE_REFUSED_BUSY = "device-switch-busy"
TOGGLE_REFUSED_HUNG = "device-reload-hung"
# The `reason` on the `microphone` on event when the follower, not the
# operator, re-opened a microphone that had died (ruling R10).
FOLLOWER_RESTART_REASON = "device-restarted"


class MicrophoneToggle:
    """Releases or re-opens the INTERVIEWER device while the interview runs.

    Lived as a closure inside `app/main.py::_run_start` until 2026-11-30, where
    no test could reach it -- which is how "mic off" then "mic on" shipped
    killing the capture thread it had just restarted, while reporting on. Out
    here it is driven by `test_mic_toggle_reopen.py` with the real capture and
    supervisor and only PortAudio stubbed.

    **The supervisor is stopped FIRST and started LAST, and that ordering is
    the whole correctness argument.** `StreamSupervisor` exists to notice a
    stream that has gone quiet. A microphone the operator switched off is quiet
    on purpose, and leaving the supervisor watching it would fire exactly the
    alarm it was built for, at exactly the moment it is wrong.

    The STT worker is deliberately left running. It reads from the capture
    queue and simply receives nothing; stopping and restarting an engine
    session mid-interview is a network round-trip and a new session id for no
    gain the operator can see.

    Every outcome prints a `[mic-state]` line read from the TRACKER, never from
    the request (see `MicrophoneState`).

    `pairs` is the interview's own list of stream pairs, shared with the status
    poller and the shutdown, so a microphone built mid-interview is appended to
    it and is then polled and stopped like any other. `add_interviewer` builds
    an interviewer pair for a run that started without one and opens NOTHING:
    this class starts its worker, capture and supervisor.

    **After a capture failure, "mic on" resolves the device afresh**
    (2026-11-30, audit finding I2 of 7b57712; the user's decision).
    `resolve_device` is the interview's own side resolver, the one session
    start and the supervisor's device watch use: the operator's pinned device
    (`--interviewer-device`) if one was pinned, otherwise the CURRENT default
    input. A failure is a capture that died (its thread stopped, or a device
    change failed to open) or a "mic on" that failed to open. Before this, the
    click re-opened the device the capture LAST held -- after a failed change
    to a headset, the old microphone -- and the operator could not reach the
    device Windows had moved to for the rest of the call. A plain "mic off"
    then "mic on" with nothing failed re-opens the device it released, exactly
    as before: the resolver is not consulted.

    **With the device follower** (2026-11-30, device-follow engine) every
    "mic on" resolves (`resolve_every_on`): the resolver is the follower's, and
    the device it names is the one the call is using NOW. The toggle holds the
    follower's `switch_lock` for the whole of an open or a release, so a device
    switch never lands in the middle of one, and flips the tracker on only
    after the open succeeded. It REFUSES (tracker unmoved, a `[mic-state]`
    line, a `microphone` event saying why) rather than wait more than
    `SWITCH_LOCK_TIMEOUT_S` for the lock, and while the follower is hung.

    The first "mic on" of a run begun without a mic builds its pair and opens
    the STT session (a network round trip) OUTSIDE the lock; only the device
    open is inside it. `prepare_open(pair)` runs under the lock before every
    open: the interview uses it to hand the capture the LIVE PortAudio and to
    tell the follower about it.

    `wanted` is the operator's intent, which the follower reads to decide
    whether the mic side is to be followed and, once dead, restarted (ruling
    R13). Only the operator's verbs move it: a "mic off" that was not refused
    sets it False, a "mic on" that opened sets it True. A capture that dies
    reports the mic off but leaves `wanted` as it was.
    """

    def __init__(
        self,
        *,
        pairs: list,
        state: MicrophoneState,
        store,
        emit: "Callable[[str], None]",
        add_interviewer: "Callable[[], object]",
        resolve_device: "Callable[[], DeviceInfo]",
        speaker: str = "interviewer",
        switch_lock: "Optional[threading.Lock]" = None,
        is_hung: "Callable[[], bool]" = lambda: False,
        resolve_every_on: bool = False,
        prepare_open: "Callable[[object], None]" = lambda pair: None,
    ) -> None:
        self._pairs = pairs
        self.state = state
        self._store = store
        self._emit = emit
        self._add_interviewer = add_interviewer
        self._resolve_device = resolve_device
        self._speaker = speaker
        self._switch_lock = switch_lock
        self._is_hung = is_hung
        self._resolve_every_on = resolve_every_on
        self._prepare_open = prepare_open
        # The operator's intent (see the class docstring). Starts where the
        # run did: on when the interview opened a microphone.
        self._wanted = state.is_on
        # Whether the next "mic on" must resolve the device afresh: set by a
        # capture failure, cleared only by an open that SUCCEEDED. Written from
        # the supervisor's thread (`capture_died`) and the control channel's;
        # a single bool, so no lock.
        self._owes_resolve = False

    @property
    def wanted(self) -> bool:
        return self._wanted

    def _report(self) -> None:
        self._emit(microphone_state_line(self.state.is_on))

    def _pair(self):
        return next((p for p in self._pairs if p.speaker == self._speaker), None)

    def set(self, enabled: bool) -> None:
        """The handler for the `mic on` / `mic off` verbs. Called from the
        control channel's thread; never raises, and never blocks for longer
        than `SWITCH_LOCK_TIMEOUT_S`."""
        if enabled and self._pair() is None:
            # Built before the lock: opening an STT session can take seconds,
            # and the follower must not wait on it. Nothing here opens a device.
            if self._is_hung():
                self._refuse(enabled, TOGGLE_REFUSED_HUNG)
                return
            if self._build_interviewer() is None:
                return
        lock = self._switch_lock
        if lock is not None and not lock.acquire(timeout=SWITCH_LOCK_TIMEOUT_S):
            self._refuse(enabled, TOGGLE_REFUSED_BUSY)
            return
        try:
            # Read under the lock: a reload that hangs releases it (R12) with
            # this flag already set, so a click that waited sees it here.
            if self._is_hung():
                self._refuse(enabled, TOGGLE_REFUSED_HUNG)
                return
            self._apply(enabled)
        finally:
            if lock is not None:
                lock.release()

    def _refuse(self, enabled: bool, reason: str) -> None:
        """Nothing moved: the tracker and `wanted` stay, the panel is told the
        state it is really in, and the transcript says the click was refused."""
        logger.warning("microphone toggle refused enabled=%s reason=%s", enabled, reason)
        self._store.append_event(
            event="microphone",
            detail={"enabled": enabled, "error_type": TOGGLE_REFUSED, "reason": reason},
        )
        self._report()

    def _apply(self, enabled: bool) -> None:
        if not enabled:
            self._wanted = False  # the operator's word, whether or not the release works
        pair = self._pair()
        if pair is None:
            if not enabled:
                # Already off, and nothing to release. Report it so the panel
                # agrees rather than waiting for an answer that never comes.
                self._report()
                return
            pair = self._build_interviewer()
            if pair is None:
                return
        elif enabled == self.state.is_on and not pair.capture.is_dead:
            # Already there. A second "mic on" used to call `capture.start()`
            # again: a second device stream and a second thread on one queue.
            self._wanted = enabled
            self._report()
            return
        # The device this click tries to open, once known -- for the event.
        attempted: "Optional[DeviceInfo]" = None
        reresolved = False
        try:
            if enabled:
                if pair.capture.is_dead:
                    # It died under us (reported off by `capture_died`). Its
                    # supervisor is still running and its device may still be
                    # held: tear both down before the fresh open.
                    self._owes_resolve = True
                    pair.supervisor.stop()
                    pair.capture.stop()
                self._prepare_open(pair)
                attempted = pair.capture.device
                if self._owes_resolve or self._resolve_every_on:
                    # Raises `DeviceOpenError` for a pinned device that is not
                    # here -- never a fallback to the default (the pin is an
                    # instruction about THIS interview).
                    attempted = None  # a resolver that raises chose no device
                    attempted = self._resolve_device()
                    reresolved = True
                    pair.capture.start(attempted)
                else:
                    pair.capture.start()
                pair.supervisor.start()
                self._owes_resolve = False
            else:
                pair.supervisor.stop()
                pair.capture.stop()
        except Exception as exc:  # noqa: BLE001 -- a failed toggle must not end the interview
            self._report_failed_toggle(enabled, exc, attempted)
            return

        # Recorded in the transcript, because it changes what the transcript
        # MEANS: a gap on the interviewer track is either a silent operator or
        # a released device, and nothing else on disk can tell those apart.
        # An "on" names the device it opened: after a re-resolution that is
        # not necessarily the one the interview started with.
        self.state.record(enabled)
        if enabled:
            self._wanted = True
        detail: "dict[str, object]" = {"enabled": enabled}
        if enabled:
            detail["device"] = display_name(pair.capture.device)
            if reresolved:
                detail["reresolved"] = True
        self._store.append_event(event="microphone", detail=detail)
        logger.info("microphone %s", "on" if enabled else "off (device released)")
        self._report()

    def restart_for_follower(self, device: DeviceInfo) -> None:
        """The device follower re-opens a microphone that died (ruling R10),
        on `device`, the way "mic on" after a failure does: supervisor stopped,
        capture stopped, the new device opened, the supervisor STARTED again
        (which re-arms its one-shot `dead` report, so a second death is told).

        Called WITH the follower's `switch_lock` held: it must not take it
        (a plain Lock is not re-entrant).

        The follower may see the death before the supervisor's next poll does,
        and stopping the supervisor here would then swallow its report: so the
        death is told first, as `capture_died` tells it (tracker off, a
        `microphone` off event, `[mic-state] off`). A failed open raises (the
        follower records it) with the supervisor started again, so the side is
        still watched and its death on the record."""
        pair = self._pair()
        if pair is None:
            raise RuntimeError("no interviewer stream to restart")
        pair.supervisor.stop()
        if pair.capture.is_dead:
            self.capture_died()  # a no-op if the supervisor already told it
        pair.capture.stop()
        self._prepare_open(pair)
        try:
            pair.capture.start(device)
        except Exception:
            self._owes_resolve = True
            pair.supervisor.start()
            raise
        pair.supervisor.start()
        self._owes_resolve = False
        self.state.record(True)
        self._store.append_event(
            event="microphone",
            detail={"enabled": True, "device": display_name(pair.capture.device),
                    "reason": FOLLOWER_RESTART_REASON},
        )
        logger.info("microphone restarted by the device follower")
        self._report()

    def _report_failed_toggle(
        self, enabled: bool, exc: Exception, attempted: "Optional[DeviceInfo]",
    ) -> None:
        """A toggle that did not move the device: the tracker stays where it
        was and the transcript says so. A failed "on" names the device it
        tried to open, if it got as far as choosing one, and carries a
        `DeviceOpenError`'s own message, which is written for the operator and
        names the device and a remedy -- a pinned device that is not here says
        which pin. Any other exception is recorded by TYPE only, like every
        other failure this program records."""
        if enabled:
            # A failed open is a capture failure: the next click resolves
            # afresh instead of retrying this device for the rest of the call.
            self._owes_resolve = True
        logger.error(
            "toggling the microphone failed enabled=%s error_type=%s",
            enabled, type(exc).__name__,
        )
        detail: "dict[str, object]" = {"enabled": enabled, "error_type": type(exc).__name__}
        if enabled and attempted is not None:
            detail["device"] = display_name(attempted)
        if isinstance(exc, DeviceOpenError):
            # The full message (with any list of other devices) goes to the
            # operator's console and log, as at session start; the transcript
            # gets the part that names the device that failed.
            logger.error("microphone not opened: %s", exc)
            detail["reason"] = exc.record_reason
        self._store.append_event(event="microphone", detail=detail)
        self._report()

    def _build_interviewer(self):
        """A run started with `--only interviewee` has no interviewer pair.
        The toggle used to find none and fall through in SILENCE; then it built
        one and failed with a KeyError, because the run had resolved an STT
        engine only for the side it started with. `add_interviewer` now
        resolves its own. Returns `None` after reporting a failure."""
        try:
            pair = self._add_interviewer()
            # The STT session opens here, not at construction. A run that never
            # enables the microphone therefore never opens one -- which is why
            # this is lazy rather than built up front and left idle. Appended
            # only once it has started, so a failed start leaves no half-built
            # pair for the next click to find.
            pair.worker.start()
            self._pairs.append(pair)
            self._owes_resolve = False
        except Exception as exc:  # noqa: BLE001 -- no microphone is a condition, not a crash
            logger.error(
                "could not add a microphone to this run error_type=%s", type(exc).__name__
            )
            self._store.append_event(
                event="microphone",
                detail={"enabled": True, "error_type": type(exc).__name__},
            )
            self._report()
            return None
        return pair

    def capture_died(self) -> None:
        """The interviewer's capture thread stopped on its own (its supervisor
        has already written the durable `dead` event). Called from the
        supervisor's thread, so it touches no thread itself: it only moves the
        tracker and tells the overlay, which then shows MIC OFF over a device
        that is no longer being read -- the truth -- and the operator's next
        click is a fresh open."""
        # Whatever the tracker says, the device this capture held has failed:
        # the next "mic on" resolves afresh rather than re-opening it.
        self._owes_resolve = True
        if not self.state.is_on:
            return
        self.state.record(False)
        # A `microphone` off event as well as the supervisor's `dead`: the
        # interviewer's audio clock stopped HERE, and `app/session/mic_skew.py`
        # finds the stretch to take out of the interviewer's latency figures
        # from these events alone. `reason` says it was not the operator.
        self._store.append_event(
            event="microphone", detail={"enabled": False, "reason": CAPTURE_STOPPED_REASON},
        )
        logger.error("microphone capture stopped -- reporting it off")
        self._report()
