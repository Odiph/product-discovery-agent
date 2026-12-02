"""The device follower: keeps each capture side on the device the call is using.

It composes the parts built before it: the Core Audio seam says what Windows
sees (`system_audio`), the pure rules say which endpoint each side should be on
and hold a change back until it settles (`follow`), the judge says whether a
side is hearing (`input_health`), and a side switches by re-opening its stream
or, for a device PortAudio has never listed, by reloading PortAudio (`reload`).
Every switch, failed switch and warning onset/recovery is recorded, and each
side's state is printed as a `[device-state]` line when it changes.

Threads: `tick()` runs on the follower's own thread, which reads Core Audio and
so stays COM-initialised (MTA) for its life. A PortAudio reload therefore runs
on a FRESH short-lived thread the follower starts and waits for (ruling R6),
at most `reload_timeout_s` (R12). `switch_lock` is held for the whole of every
switch, re-open, restart and reload; the toggle holds it while it opens the
mic, so the two never interleave.

Sides are named by speaker (`interviewer` is the mic, `interviewee` the call),
as everywhere in the record; the `[device-state]` line and each event's
`detail.side` use the overlay's words, `mic` and `call`.
"""

from __future__ import annotations

import functools
import logging
import threading
import time
from dataclasses import dataclass
from typing import AbstractSet, Any, Callable, Mapping, Optional

from app.capture.device_follow_reload import (
    REASON_NOT_FOUND,
    FollowReload,
    PendingReload,
    ReloadStillRunning,
    ReloadTimeout,
    reload_to,
    run_on_fresh_thread,
)
from app.capture.device_follow_keepalive import (  # noqa: F401 -- re-exported
    EVENT_KEEPALIVE_MOVE_FAILED,
    check_keepalive,
    move_keepalive,
)
from app.capture.device_follow_report import FollowReporter
from app.capture.device_follow_sides import (
    SideState,
    build_reading,
    devices_key,
    endpoint_ids_for,
    hold_call_fault,
    portaudio_matches,
)
from app.capture.devices import (
    DeviceInfo,
    display_name,
    resolve_default_input_device,
    resolve_default_loopback_device,
)
from app.capture.follow import (
    CALL_APPS,
    REASON_AMBIGUOUS,
    REASON_CLASH_KEPT,
    REASON_DEVICE_REMOVED,
    REASON_RELOAD,
    REASON_STALLED,
    REASON_WINDOWS_DEFAULT,
    Target,
    TargetTracker,
    call_target,
    mic_target,
)
from app.capture.input_health import (
    SPEAKER_INTERVIEWEE,
    SPEAKER_INTERVIEWER,
    STATUS_DEAD,
    STATUS_LISTENING,
    STATUS_MUTED,
    STATUS_NO_SIGNAL,
    STATUS_STALLED,
    STATUS_UNAVAILABLE,
    WITNESS_PEAK,
    judge,
)
from app.capture.system_audio import Endpoint, SystemAudio, SystemAudioUnavailable, SystemSnapshot

logger = logging.getLogger(__name__)

EVENT_DEVICE_SWITCHED = "device-switched"             # detail: side, old_device, new_device, reason
EVENT_DEVICE_SWITCH_FAILED = "device-switch-failed"   # detail: side, device, reason
EVENT_DEVICE_WARNING = "device-warning"               # detail: side, device, status (onset)
EVENT_DEVICE_WARNING_CLEARED = "device-warning-cleared"
EVENT_DEVICE_WATCH_UNAVAILABLE = "device-watch-unavailable"
EVENT_DEVICE_CLASH_KEPT = "device-clash-kept"         # detail: side, device, clash_with (no switch)

REASON_NO_TARGET = "no-target"   # the rules named no endpoint at session start
REASON_RELOAD_TIMEOUT = "reload-timeout"
REASON_REOPENED = "reopened"     # a dead side restarted on the endpoint it already had
# A sound episode on the call's output ends only after this long of a quiet
# meter in a row: one quiet tick in a word gap must not reset the 3 s clock.
WITNESS_GAP_S = 1.5
WARNING_STATUSES = frozenset({STATUS_STALLED, STATUS_NO_SIGNAL, STATUS_MUTED, STATUS_DEAD})
_STOP_JOIN_S = 5.0


@dataclass(frozen=True)
class FollowerConfig:
    """The judge's thresholds (stall 3 s, the 10 s listening prompt) live in
    `input_health` and the overlay, not here."""
    debounce_s: float = 1.5
    tick_s: float = 0.5
    sessions_every_s: float = 2.0
    reload_timeout_s: float = 10.0


@dataclass(frozen=True)
class _ReloadJob:
    """What a reload was for, kept so a late finish can be recorded."""
    speaker: str
    endpoint: Endpoint
    target: Target
    reason: str
    block: tuple
    old: DeviceInfo


class PaRef:
    """The one mutable holder of the live `PyAudio`. A reload replaces it;
    everything that opens a stream later reads `pa_ref.pa` at that moment.
    If a reload's construct() fails, or the reload hangs, it keeps the OLD
    instance, which is then terminated: every running side is dead by then."""

    def __init__(self, pa: Any) -> None:
        self.pa = pa


class DeviceFollower:
    def __init__(self, *, system: SystemAudio, store, emit: Callable[[str], None],
                 pinned: AbstractSet[str], pa_ref: PaRef, construct: Callable[[], Any],
                 mic_is_on: Callable[[], bool], pyaudio_module: Any,
                 run_reload: Optional[Callable[[Callable[[], None]], None]] = None,
                 restart_side: Optional[Callable[[str, DeviceInfo], None]] = None,
                 clock: Callable[[], float] = time.monotonic,
                 config: FollowerConfig = FollowerConfig()) -> None:
        """`restart_side(speaker, device)` restarts a DEAD side on `device`
        (R10; the app wires the mic through its toggle). It runs with
        `switch_lock` HELD and must not acquire it. `clock` measures how
        long a switch took inside one tick, so a side's clock starts when its
        new stream is open, not when the tick began."""
        self._system = system
        self._out = FollowReporter(store=store, emit=emit, pinned=pinned)
        self._pinned = frozenset(pinned)
        self._pa_ref = pa_ref
        self._construct = construct
        self._mic_is_on = mic_is_on
        self._mod = pyaudio_module
        self._run_reload = run_reload or functools.partial(
            run_on_fresh_thread, timeout_s=config.reload_timeout_s)
        self._restart_side = restart_side
        self._clock = clock
        self._config = config
        self.switch_lock = threading.Lock()
        self._captures: Mapping[str, Any] = {}
        self._keepalive = None
        self._sides = {speaker: SideState(tracker=self._new_tracker())
                       for speaker in (SPEAKER_INTERVIEWER, SPEAKER_INTERVIEWEE)}
        self._snap: Optional[SystemSnapshot] = None
        self._read_at: Optional[float] = None
        self._unavailable = False
        self._hung = False
        self._pending: Optional[tuple] = None
        self._tick_clock = 0.0
        self._last_sound: dict[str, float] = {}
        self._changed = threading.Event()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def _new_tracker(self) -> TargetTracker:
        return TargetTracker(debounce_s=self._config.debounce_s)

    def attach(self, captures: Mapping[str, Any], keepalive: Optional[Any]) -> None:
        self._captures = dict(captures)
        self._keepalive = keepalive

    def add_capture(self, side: str, capture: Any) -> None:
        """A side built mid-interview: "mic on" in a run that began without a
        mic. Replaces the mapping rather than editing it, so a tick iterating
        the old one on the follower's thread never sees it change under it."""
        self._captures = {**self._captures, side: capture}

    # -- session start and "mic on" -------------------------------------------

    def resolve(self, side: str, pa) -> DeviceInfo:
        """The rules' target for `side`, mapped to a device in `pa`. When the
        rules give nothing, or the target maps to zero or several devices, this
        falls back to today's default resolver and says why (R9): a start that
        would succeed today never fails here.

        Once captures are attached ("mic on") it uses the snapshot the tick
        keeps fresh, so the caller's thread never reads Core Audio (a reading
        thread stays COM-initialised for life); at session start, with nothing
        attached yet, it reads once -- even if the thread is already ticking --
        so the table it maps against and the snapshot are equally fresh.
        A target PortAudio does not list is blocked only at session start, when
        the table is fresh; on "mic on" the next tick reloads for it."""
        if side in self._pinned:
            raise ValueError(f"{side} is pinned; its pin chooses the device")
        state = self._sides[side]
        snap = self._snap if self._captures else None
        fresh_table = snap is None
        if snap is None:
            try:
                snap = self._system.snapshot()
            except SystemAudioUnavailable as exc:
                return self._fall_back(side, pa, type(exc).__name__, wanted=None, block=None)
        target = self._target_for(side, snap)
        state.tracker = self._new_tracker()
        state.tracker.offer(target, now_s=0.0)  # the first offer commits at once
        endpoint = snap.endpoint(target.endpoint_id) if target.endpoint_id else None
        if endpoint is None:
            return self._fall_back(side, pa, REASON_NO_TARGET, wanted=None, block=None)
        matches = portaudio_matches(self._mod, pa, endpoint)
        if len(matches) != 1:
            why = REASON_AMBIGUOUS if matches else REASON_NOT_FOUND
            blocks = matches or fresh_table
            return self._fall_back(side, pa, why, wanted=endpoint.name,
                                   block=(endpoint.id, devices_key(snap)) if blocks else None)
        device = matches[0]
        state.reason, state.failed, state.blocked = target.reason, None, None
        if target.reason == REASON_CLASH_KEPT:
            state.clash_with = state.clash_noted = target.clash_with
            self._out.record(EVENT_DEVICE_CLASH_KEPT, side, device=display_name(device),
                             clash_with=target.clash_with)
            self._out.report(side, state, display_name(device), STATUS_LISTENING, switched=False)
        return device

    def _fall_back(self, side: str, pa, why: str, *, wanted: Optional[str],
                   block: Optional[tuple]) -> DeviceInfo:
        default = (resolve_default_input_device if side == SPEAKER_INTERVIEWER
                   else resolve_default_loopback_device)
        device = default(pa)  # DeviceOpenError propagates: today's behaviour
        state = self._sides[side]
        state.reason, state.failed, state.blocked = why, wanted, block
        self._out.record(EVENT_DEVICE_SWITCH_FAILED, side, device=wanted, reason=why,
                         fallback=display_name(device))
        self._out.report(side, state, display_name(device), STATUS_LISTENING, switched=False)
        return device

    # -- the thread ---------------------------------------------------------------

    def start(self) -> None:
        """Registers for device changes and starts ticking. If Windows' device
        watch is unavailable this records and reports it, then raises
        SystemAudioUnavailable so the caller keeps today's behaviour."""
        if self._thread is not None:
            return
        try:
            self._system.start(self._on_change)
        except SystemAudioUnavailable as exc:
            self.report_watch_unavailable(type(exc).__name__)
            raise
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="device-follower", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        """Stops ticking, then the device watch. A thread still inside a
        reload after `_STOP_JOIN_S` is left to finish: the watch it may still
        read is not torn down under it (the process is exiting)."""
        self._stop.set()
        self._wake.set()
        thread, self._thread = self._thread, None
        if thread is not None:
            thread.join(timeout=_STOP_JOIN_S)
            if thread.is_alive():
                logger.warning("device follower did not stop in time; device watch left registered")
                return
        try:
            self._system.stop()
        except Exception as exc:  # noqa: BLE001 -- shutdown must finish
            logger.warning("device watch stop failed error_type=%s", type(exc).__name__)

    def _on_change(self) -> None:
        """Runs on a COM thread: only signals."""
        self._changed.set()
        self._wake.set()

    def _run(self) -> None:
        while not self._stop.is_set():
            self._wake.clear()
            try:
                self.tick(time.monotonic())
            except Exception:  # noqa: BLE001 -- the follower must outlive one bad cycle
                logger.exception("device follower tick failed")
            self._wake.wait(self._config.tick_s)

    def report_watch_unavailable(self, reason: str) -> None:
        self._unavailable = True
        self._out.record(EVENT_DEVICE_WATCH_UNAVAILABLE, None, reason=reason)
        for speaker, capture in self._captures.items():
            self._out.report(speaker, self._sides[speaker], display_name(capture.device),
                             STATUS_UNAVAILABLE, switched=False)

    # -- one cycle ------------------------------------------------------------------

    def tick(self, now_s: float) -> None:
        # First: a late reload adopted below dates its sides by this tick's
        # clock, not by the clock of the tick that hung (`_after`).
        self._tick_clock = self._clock()
        if self._hung:
            self._recover(now_s)
            if self._hung:
                return  # the reload has not come back; nothing here can be trusted (R12)
        snap = self._refresh(now_s)
        if snap is None:
            return
        self._note_call_sound(snap, now_s)
        # The call side first: the mic's clash rule reads where the call side is.
        for speaker in (SPEAKER_INTERVIEWEE, SPEAKER_INTERVIEWER):
            if speaker not in self._captures or self._hung:
                continue
            if self._stop.is_set():
                return  # a stop() whose join timed out: start no further switch
            try:
                self._tick_side(speaker, snap, now_s)
            except Exception:  # noqa: BLE001 -- one side failing must not stop the other
                logger.exception("device follower side failed speaker=%s", speaker)

    def _after(self, now_s: float) -> float:
        """`now_s` moved on by the time this tick has spent opening streams."""
        return now_s + max(0.0, self._clock() - self._tick_clock)

    def _refresh(self, now_s: float) -> Optional[SystemSnapshot]:
        due = (self._read_at is None or self._changed.is_set()
               or now_s - self._read_at >= self._config.sessions_every_s)
        if not due:
            return None if self._unavailable else self._snap
        self._changed.clear()
        self._read_at = now_s
        try:
            snap = self._system.snapshot()
        except SystemAudioUnavailable as exc:
            if not self._unavailable:
                self.report_watch_unavailable(type(exc).__name__)
            return None
        self._unavailable = False
        self._snap = snap
        return snap

    def _note_call_sound(self, snap: SystemSnapshot, now_s: float) -> None:
        for endpoint in snap.endpoints:
            if endpoint.flow != "render" or not (snap.sessions.get(endpoint.id, frozenset()) & CALL_APPS):
                continue
            peak = self._system.peak(endpoint.id)
            if peak is not None and peak > WITNESS_PEAK:
                self._last_sound[endpoint.id] = now_s

    def _tick_side(self, speaker: str, snap: SystemSnapshot, now_s: float) -> None:
        state = self._sides[speaker]
        capture = self._captures[speaker]
        if speaker == SPEAKER_INTERVIEWER and not self._mic_is_on():
            if not state.mic_off:
                # The overlay hides the mic's line while it is off: the first
                # report after "mic on" must reach it even if it repeats the
                # last one (post-impl audit 2026-11-30).
                state.reported = None
            if not state.mic_off:
                # The device of the last open it accounted for: the toggle
                # opens the new stream BEFORE it sets `wanted` again, so a
                # tick between the two finds the NEW device on the capture.
                state.off_device = state.opened_device or capture.device
            state.mic_off = True
            return
        if state.mic_off:  # "mic on": the toggle opened a fresh stream on the rules' target
            state.mic_off = False
            state.tracker = self._new_tracker()
            state.restart(now_s)
        if capture.is_dead:
            self._dead(speaker, state, capture, snap, now_s)
            return
        if not capture.is_running:
            return
        if state.opens != capture.open_count:
            if self._is_unseen_open(speaker, state, capture):
                self._unseen_open(state, now_s)
            self._note_opens(speaker)
        if state.off_device is not None:
            self._report_mic_on_switch(speaker, state, capture, snap, now_s)
        if state.dead_reported:  # brought back by someone else (the operator's "mic on")
            state.dead_reported = False
            state.restart(now_s)
        if state.switch_s is None:
            state.restart(now_s)
        if speaker not in self._pinned and self._follow(speaker, state, capture, snap, now_s):
            return
        if self._hung:
            return
        self._judge(speaker, state, capture, snap, now_s)

    @staticmethod
    def _is_unseen_open(speaker: str, state: SideState, capture) -> bool:
        """The mic holds a stream the follower did not open and has not
        accounted for. Only the mic has an operator who opens it; a seen
        "mic off" (`off_device` set) is already handled as one."""
        return (speaker == SPEAKER_INTERVIEWER and state.opens is not None
                and state.opens != capture.open_count and state.off_device is None)

    def _unseen_open(self, state: SideState, now_s: float) -> None:
        """A new stream the follower neither opened nor saw coming: the
        operator's off and on inside one tick (it samples `mic_is_on()` once
        a tick). Handled like a seen "mic on": the stream must prove itself
        again, and a different device is a switch (R20)."""
        state.off_device = state.opened_device
        state.tracker = self._new_tracker()
        state.restart(now_s)

    def _caught_unseen_open(self, now_s: float) -> bool:
        """Under `switch_lock`, before the follower opens a stream itself: an
        operator's open since this side was ticked is told NOW, or the
        follower's own open (and `_note_opens` after it) would swallow it.
        True when one was caught: the follower's open waits a tick, decided
        afresh against the stream the operator just opened (audit 2026-12-01)."""
        capture = self._captures.get(SPEAKER_INTERVIEWER)
        if capture is None or self._snap is None or not self._mic_is_on():
            return False
        if capture.is_dead or not capture.is_running:
            return False
        state = self._sides[SPEAKER_INTERVIEWER]
        if not self._is_unseen_open(SPEAKER_INTERVIEWER, state, capture):
            return False
        self._unseen_open(state, now_s)
        self._note_opens(SPEAKER_INTERVIEWER)
        self._report_mic_on_switch(SPEAKER_INTERVIEWER, state, capture, self._snap, now_s)
        return True

    def _note_opens(self, *speakers: str) -> None:
        """The follower opened these sides itself (or has accounted for an
        open): their next open_count change is someone else's. Called under
        `switch_lock` right after the open, so a toggle cannot slip between."""
        for speaker in speakers or tuple(self._captures):
            capture = self._captures.get(speaker)
            if capture is not None:
                state = self._sides[speaker]
                state.opens, state.opened_device = capture.open_count, capture.device

    def _report_mic_on_switch(self, speaker: str, state: SideState, capture,
                              snap: SystemSnapshot, now_s: float) -> None:
        """R20: "mic on" opened a different device from the one the mic had
        before it was turned off: that is a switch, and it is shown as one."""
        old, state.off_device = state.off_device, None
        if speaker in self._pinned or display_name(old) == display_name(capture.device):
            return
        target = self._target_for(speaker, snap)
        state.tracker.offer(target, now_s=now_s)
        committed = state.tracker.committed or target
        self._switched(speaker, state, capture, old, committed.reason, committed.clash_with,
                       self._after(now_s))

    # -- following --------------------------------------------------------------------

    def _target_for(self, speaker: str, snap: SystemSnapshot) -> Target:
        if speaker == SPEAKER_INTERVIEWEE:
            return call_target(snap, last_sound=self._last_sound)
        call = self._captures.get(SPEAKER_INTERVIEWEE)
        if call is not None:
            ids = endpoint_ids_for(snap, SPEAKER_INTERVIEWEE, call.device)
            call_id = ids[0] if ids else None
        else:
            call_id = call_target(snap, last_sound=self._last_sound).endpoint_id
        return mic_target(snap, call_endpoint_id=call_id)

    def _follow(self, speaker: str, state: SideState, capture, snap: SystemSnapshot,
                now_s: float) -> bool:
        """True when the side switched this cycle (it has already reported)."""
        target = self._target_for(speaker, snap)
        state.tracker.offer(target, now_s=now_s)
        desired = state.tracker.committed
        current = endpoint_ids_for(snap, speaker, capture.device)
        if target.reason != REASON_CLASH_KEPT:
            state.clash_noted = None
        elif target.endpoint_id in current and state.clash_noted != target.clash_with:
            self._note_clash_in_place(speaker, state, capture, target)
        if desired is None or desired.endpoint_id is None:
            return False
        if desired.endpoint_id in current:
            if state.failed is not None:
                state.failed = state.blocked = state.reason = None
            return False
        endpoint = snap.endpoint(desired.endpoint_id)
        block = (desired.endpoint_id, devices_key(snap))
        if endpoint is None or state.blocked == block:
            return False
        reason = desired.reason
        if not current and reason == REASON_WINDOWS_DEFAULT:
            reason = REASON_DEVICE_REMOVED
        return self._switch(speaker, state, capture, endpoint, desired, reason, block, now_s)

    def _may_switch(self, speaker: str, capture) -> bool:
        """Re-checked under the lock: the toggle may have turned the mic off."""
        if capture.is_dead or not capture.is_running:
            return False
        return speaker != SPEAKER_INTERVIEWER or self._mic_is_on()

    def _switch(self, speaker: str, state: SideState, capture, endpoint: Endpoint,
                target: Target, reason: str, block: tuple, now_s: float) -> bool:
        matches = portaudio_matches(self._mod, self._pa_ref.pa, endpoint)
        if len(matches) > 1:
            return self._fail(speaker, state, capture, endpoint.name, REASON_AMBIGUOUS, block)
        if not matches:
            return self._reload_to(speaker, state, capture, endpoint, target, reason, block, now_s)
        with self.switch_lock:
            if not self._may_switch(speaker, capture):
                return False
            if speaker == SPEAKER_INTERVIEWER and self._caught_unseen_open(now_s):
                return False
            old = capture.device
            try:
                capture.reopen(matches[0])
            except Exception as exc:  # noqa: BLE001 -- stay on the old device, say so
                return self._fail(speaker, state, capture, endpoint.name, type(exc).__name__, block)
            self._note_opens(speaker)
            if speaker == SPEAKER_INTERVIEWEE:
                move_keepalive(self._keepalive, pyaudio_module=self._mod, pa=self._pa_ref.pa,
                               render_name=endpoint.name, out=self._out)
        self._switched(speaker, state, capture, old, reason, target.clash_with, self._after(now_s))
        return True

    def _reload_to(self, speaker: str, state: SideState, capture, endpoint: Endpoint,
                   target: Target, reason: str, block: tuple, now_s: float) -> bool:
        """A device PortAudio has not listed: rebuild PortAudio. If even the new
        table cannot map it, the side re-opens the device it had and the
        failure is recorded and shown, never silent."""
        with self.switch_lock:
            if not self._may_switch(speaker, capture):
                return False
            if self._caught_unseen_open(now_s):  # a reload re-opens the mic too
                return False
            job = _ReloadJob(speaker, endpoint, target, reason, block, capture.device)
            try:
                done = reload_to(
                    pyaudio_module=self._mod, pa=self._pa_ref.pa, construct=self._construct,
                    captures=self._captures, keepalive=self._keepalive,
                    run_reload=self._run_reload, speaker=speaker, endpoint=endpoint)
            except ReloadStillRunning as exc:
                self._hang(job, exc.pending)
                return False
            except ReloadTimeout:  # a runner that cannot say which thread: never adoptable
                self._hang(job, PendingReload(None, {}, {}))
                return False
            except Exception as exc:  # noqa: BLE001 -- construct failed: every running side is dead
                logger.error("portaudio reload failed error_type=%s", type(exc).__name__)
                self._fail_all(job, type(exc).__name__)
                return False
            self._adopt(done)
        return self._finish_reload(job, done, now_s)

    def _adopt(self, done: FollowReload) -> None:
        """Under switch_lock: the new PortAudio becomes THE PortAudio."""
        self._pa_ref.pa = done.result.pa
        self._note_opens()  # the reload resumed every running side
        call = self._captures.get(SPEAKER_INTERVIEWEE)
        if call is not None:
            check_keepalive(self._keepalive, render_name=display_name(call.device), out=self._out)

    def _finish_reload(self, job: "_ReloadJob", done: FollowReload, now_s: float) -> bool:
        speaker, endpoint = job.speaker, job.endpoint
        state, capture = self._sides[speaker], self._captures[speaker]
        # Every other side that resumed is on a NEW stream: its switch clock,
        # held fault and spent stall re-open start over, as after any switch.
        for side, _cap in self._reporting_sides():
            if side != speaker and side not in done.result.failed:
                self._sides[side].restart(self._after(now_s))
        for side, error in done.result.failed.items():
            if side != speaker:
                other = self._captures[side]
                self._fail(side, self._sides[side], other, display_name(other.device), error, None)
        if speaker in done.result.failed:
            return self._fail(speaker, state, capture, endpoint.name,
                              done.result.failed[speaker], job.block)
        if done.unmapped:
            state.restart(self._after(now_s))  # its stream was re-opened on the old device
            return self._fail(speaker, state, capture, endpoint.name, done.unmapped, job.block)
        self._switched(speaker, state, capture, job.old, REASON_RELOAD, job.target.clash_with,
                       self._after(now_s), cause=job.reason, gap_ms=done.result.gap_ms)
        return True

    def _reporting_sides(self):
        """Every attached side, less a mic the operator has off (it says nothing)."""
        for side, cap in self._captures.items():
            if side == SPEAKER_INTERVIEWER and not self._mic_is_on():
                continue
            yield side, cap

    def _fail_all(self, job: "_ReloadJob", reason: str, status: Optional[str] = None) -> None:
        for side, cap in self._reporting_sides():
            name = job.endpoint.name if side == job.speaker else display_name(cap.device)
            # A side already dead was not frozen by the reload: it stays "dead"
            # (audit 2026-12-01).
            self._fail(side, self._sides[side], cap, name, reason,
                       job.block if side == job.speaker else None,
                       status=None if cap.is_dead else status)

    def quiesce_for_shutdown(self) -> bool:
        """After `stop()`: True when no reload can be touching PortAudio, with
        `switch_lock` HELD (the caller releases it once PortAudio is
        terminated). False when a reload is still running past its own bound,
        or hung: then PortAudio must NOT be terminated -- Pa_Terminate racing
        a reload's Pa_Initialize on another thread can crash the process or
        block it before the session is closed."""
        if not self.switch_lock.acquire(timeout=self._config.reload_timeout_s + 1.0):
            return False
        if self._hung:
            self.switch_lock.release()
            return False
        return True

    @property
    def is_hung(self) -> bool:
        """A PortAudio reload outlived its timeout and has not come back yet:
        nothing may open a stream (the toggle refuses "mic on")."""
        return self._hung

    def _hang(self, job: "_ReloadJob", pending: PendingReload) -> None:
        """R12: the reload thread did not come back in time. Both sides sit
        suspended (pacing synthesized frames); say so once and stop following
        until the thread finishes (`_recover`)."""
        self._hung = True
        self._pending = (job, pending)
        logger.error("portaudio reload hung; the device follower has stopped following")
        self._fail_all(job, REASON_RELOAD_TIMEOUT, status=STATUS_STALLED)

    def _recover(self, now_s: float) -> None:
        """A hung reload that has since finished is adopted like a prompt one."""
        job, pending = self._pending
        if not pending.done:
            return
        with self.switch_lock:
            self._hung, self._pending = False, None
            try:
                done = pending.outcome()
            except Exception as exc:  # noqa: BLE001 -- it failed late: say so for every side
                logger.error("late portaudio reload failed error_type=%s", type(exc).__name__)
                self._fail_all(job, type(exc).__name__)
                return
            self._adopt(done)
        logger.warning("portaudio reload finished late gap_ms=%d", done.result.gap_ms)
        for side, _cap in self._reporting_sides():
            if side != job.speaker and side not in done.result.failed:
                other = self._sides[side]
                other.failed = other.reason = None  # the hang's reload-timeout (`_hang`)
        self._finish_reload(job, done, now_s)  # restarts their state

    def _switched(self, speaker: str, state: SideState, capture, old: DeviceInfo, reason: str,
                  clash_with: Optional[str], opened_s: float, **extra: Any) -> None:
        stalled = reason == REASON_STALLED
        self._out.record(EVENT_DEVICE_SWITCHED, speaker, old_device=display_name(old),
                         new_device=display_name(capture.device), reason=reason,
                         clash_with=clash_with, **extra)
        state.reason = reason
        if not stalled:
            state.clash_with = state.clash_noted = clash_with
            state.failed = state.blocked = None
        state.restart(opened_s, keep_stall=stalled)
        state.status = STATUS_LISTENING
        self._out.report(speaker, state, display_name(capture.device), STATUS_LISTENING,
                         switched=True)

    def _fail(self, speaker: str, state: SideState, capture, device_name: str, reason: str,
              block: Optional[tuple], *, status: Optional[str] = None) -> bool:
        self._out.record(EVENT_DEVICE_SWITCH_FAILED, speaker, device=device_name, reason=reason)
        state.reason, state.failed = reason, device_name
        if block is not None:  # a failed stall re-open must not lift another target's block
            state.blocked = block
        if status is not None:
            # A warning shown is a warning recorded (edge-triggered), like the judge's.
            self._edge(speaker, state, capture, status)
            state.status = status
        self._out.report(speaker, state, display_name(capture.device),
                         state.status or STATUS_LISTENING, switched=False)
        return False

    def _note_clash_in_place(self, speaker: str, state: SideState, capture, target: Target) -> None:
        """Windows offered a headset's hands-free mic and the side kept its own:
        no stream changes (no gap), but the operator is told why it did not follow."""
        name = display_name(capture.device)
        state.reason, state.clash_with, state.clash_noted = (
            REASON_CLASH_KEPT, target.clash_with, target.clash_with)
        self._out.record(EVENT_DEVICE_CLASH_KEPT, speaker, device=name, clash_with=target.clash_with)
        self._out.report(speaker, state, name, state.status or STATUS_LISTENING, switched=False)

    # -- a dead side -----------------------------------------------------------------------

    def _dead(self, speaker: str, state: SideState, capture, snap: SystemSnapshot,
              now_s: float) -> None:
        """R11: say it once (a `dead` line and a warning onset). R10: a
        system-mode side is restarted on its committed target, once per
        (endpoint, devices); a pinned side only reports."""
        if not state.dead_reported:
            state.dead_reported = True
            self._edge(speaker, state, capture, STATUS_DEAD)
            state.status = STATUS_DEAD
            self._out.report(speaker, state, display_name(capture.device), STATUS_DEAD,
                             switched=False)
        if speaker in self._pinned or self._restart_side is None:
            return
        state.tracker.offer(self._target_for(speaker, snap), now_s=now_s)
        desired = state.tracker.committed
        endpoint = snap.endpoint(desired.endpoint_id) if desired and desired.endpoint_id else None
        if endpoint is None:
            return
        attempt = (endpoint.id, devices_key(snap))
        if state.restart_tried == attempt:
            return
        state.restart_tried = attempt
        matches = portaudio_matches(self._mod, self._pa_ref.pa, endpoint)
        if len(matches) != 1:
            why = REASON_AMBIGUOUS if matches else REASON_NOT_FOUND
            self._fail(speaker, state, capture, endpoint.name, why, None)
            return
        with self.switch_lock:
            if not capture.is_dead:
                return
            if speaker == SPEAKER_INTERVIEWER and not self._mic_is_on():
                return
            old = capture.device
            same = endpoint.id in endpoint_ids_for(snap, speaker, old)
            try:
                self._restart_side(speaker, matches[0])
            except Exception as exc:  # noqa: BLE001 -- stays dead, said so
                self._fail(speaker, state, capture, endpoint.name, type(exc).__name__, None)
                return
            self._note_opens(speaker)
            if speaker == SPEAKER_INTERVIEWEE and not same:
                # The call moved to another output: the keep-alive goes with it.
                move_keepalive(self._keepalive, pyaudio_module=self._mod, pa=self._pa_ref.pa,
                               render_name=endpoint.name, out=self._out)
        state.dead_reported = False
        self._switched(speaker, state, capture, old, REASON_REOPENED if same else REASON_DEVICE_REMOVED,
                       desired.clash_with, self._after(now_s))

    # -- judging ------------------------------------------------------------------------

    def _judge(self, speaker: str, state: SideState, capture, snap: SystemSnapshot,
               now_s: float) -> None:
        ids = endpoint_ids_for(snap, speaker, capture.device)
        endpoint = snap.endpoint(ids[0]) if ids else None
        windows_peak = muted = witnessed = None
        if endpoint is not None:
            muted = self._system.is_muted(endpoint.id)
            if speaker == SPEAKER_INTERVIEWEE:
                windows_peak = self._system.peak(endpoint.id)
        if speaker == SPEAKER_INTERVIEWEE:
            witnessed, windows_peak = self._witness(state, windows_peak, now_s)
        reading = build_reading(state, speaker, capture, now_s, windows_peak=windows_peak,
                                muted=muted, hands_free=bool(endpoint and endpoint.hands_free),
                                witnessed_s=witnessed)
        status = judge(reading)
        if speaker == SPEAKER_INTERVIEWEE:
            status = hold_call_fault(state, capture.health, status, now_s)
        if status == STATUS_STALLED and not state.stall_reopened:
            if self._reopen_stalled(speaker, state, capture, now_s):
                return
        self._edge(speaker, state, capture, status)
        state.status = status
        self._out.report(speaker, state, display_name(capture.device), status, switched=False)

    @staticmethod
    def _witness(state: SideState, peak: Optional[float], now_s: float):
        """(seconds of the current sound episode or None, the peak to judge by).

        The meter is sampled once a tick and speech has gaps between words, so
        one quiet tick does not end an episode: only WITNESS_GAP_S of quiet in a
        row does. Inside an episode the judge sees the episode's last loud peak.
        A new episode starts its clock fresh, so an answer's first moment (the
        meter up before the loopback's next buffer) is never 3 s of fault."""
        if peak is not None and peak > WITNESS_PEAK:
            if state.witness_since is None:
                state.witness_since = now_s
            state.witness_last_s, state.witness_peak = now_s, peak
        elif state.witness_since is not None and now_s - state.witness_last_s >= WITNESS_GAP_S:
            state.witness_since = None
        if state.witness_since is None:
            return None, peak
        # Witnessed sound only: a quiet tail inside the episode adds nothing.
        return state.witness_last_s - state.witness_since, state.witness_peak

    def _reopen_stalled(self, speaker: str, state: SideState, capture, now_s: float) -> bool:
        """The one automatic re-open of the same device; a second stall stays warned."""
        state.stall_reopened = True
        with self.switch_lock:
            if not self._may_switch(speaker, capture):
                return False
            if speaker == SPEAKER_INTERVIEWER and self._caught_unseen_open(now_s):
                return True  # a fresh stream: this stall judged the old one
            device = capture.device
            try:
                capture.reopen(device)
            except Exception as exc:  # noqa: BLE001 -- stays on the stalled stream, warned
                self._fail(speaker, state, capture, display_name(device), type(exc).__name__, None)
                return False
            self._note_opens(speaker)
        self._switched(speaker, state, capture, device, REASON_STALLED, None, self._after(now_s))
        return True

    def _edge(self, speaker: str, state: SideState, capture, status: str) -> None:
        warning = status if status in WARNING_STATUSES else None
        if warning == state.warning:
            return
        device = display_name(capture.device)
        if warning is None:
            # No proof of sound since a fresh open: the stream was only re-opened.
            reopened = state.reopened and not state.heard
            self._out.record(EVENT_DEVICE_WARNING_CLEARED, speaker, device=device,
                             status=state.warning, reason=REASON_REOPENED if reopened else None)
        else:
            state.reopened = False
            self._out.record(EVENT_DEVICE_WARNING, speaker, device=device, status=warning)
        state.warning = warning
