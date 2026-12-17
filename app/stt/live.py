"""The engine registry and the engine-agnostic stream worker. This is where
`app/config.STT_ENGINE` becomes an actual `StreamingEngine` instance -- the
one place that chain runs through (phase_specification key_links, STT-03).

`StreamWorker` may name no vendor and must work unchanged for any registered
factory: it owns a `StreamingSession` and therefore its socket, from exactly
one thread (S5), drains the capture queue, sends audio, polls for segments,
and hands each finalized segment to the store.

Phase 3 (03-01-PLAN.md §P3): after `append_segment`, a finalized record
optionally crosses the thread -> asyncio boundary via `asyncio.run_coroutine_threadsafe`,
to whatever `broadcast` callable was supplied at construction. Both `loop` and
`broadcast` default to `None`, so every pre-Phase-3 test keeps passing
unchanged. `StreamWorker` must NEVER import anything from `app.web` -- it
takes a plain callable, which is also what makes this bridge unit-testable
without any server at all. The one rule that matters most: `_persist` must
NEVER call `.result()` on the future this produces -- that would block this
real-time STT thread until every connected client's `send()` completes,
coupling STT throughput to a possibly-dead browser (OPS-05). A done-callback
records any broadcast failure as a named store event instead.

Phase 4 (04-01-PLAN.md §C3): `StreamWorker` also gains one optional
`segment_hook`, called synchronously after the unchanged `append_segment` and
after the broadcast bridge above. It defaults to `None`, exactly like `loop`/
`broadcast`, so every pre-Phase-4 test keeps passing unchanged. It takes a
plain callable and this module must NEVER import anything from `app.coach` --
in production the hook IS `CoverageDetector.submit`, which only enqueues and
returns (never blocks, never touches the network), so calling it
synchronously here is safe; a raising hook is caught and logged, never
allowed to kill this thread.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import dataclasses
import logging
import queue
import threading
import time
from typing import Awaitable, Callable, Iterable, Optional

from benchmark.engines.base import Segment, StreamingEngine
from app import config as config_mod
from app.capture.stream import CaptureFrame
from app.stt.backoff import backoff_delay_s
from app.session.audio_writer import AudioWriter
from app.session.store import SegmentRecord, SessionStore

logger = logging.getLogger(__name__)

EngineFactory = Callable[[], StreamingEngine]

# While stopping, an engine call in flight longer than this is cut: stop must
# finish inside the overlay's 20 s kill, and a healthy send or poll takes
# milliseconds. (`close`, which waits for the last words, is never timed.)
STOP_STALL_S = 2.0

_REGISTRY: dict[str, EngineFactory] = {}


class UnknownEngineError(Exception):
    """Raised for an engine name with no registered factory. The message
    names the available engines so the caller can fix it immediately."""


class EngineNotReadyError(Exception):
    """Raised when a resolved engine cannot open a session -- a missing API
    key, most often -- discovered BEFORE anything is opened or created.

    A separate type from `UnknownEngineError` because the two have different
    fixes: one means the engine NAME is wrong, the other means the environment
    is. Both are the operator's to fix, and neither should ever reach them as
    a traceback.

    Vendor-agnostic on purpose. `preflight_engines` below converts whatever the
    engine raised into this type, which is what lets `app/main.py` catch a
    missing Soniox key without importing a vendor module -- the rule this
    module's own docstring sets out and which `StreamWorker` already keeps.
    """


def register_engine(name: str, factory: EngineFactory) -> None:
    _REGISTRY[name] = factory


def available_engines() -> tuple[str, ...]:
    return tuple(_REGISTRY.keys())


def get_engine(name: str) -> StreamingEngine:
    try:
        factory = _REGISTRY[name]
    except KeyError as exc:
        raise UnknownEngineError(
            f"Unknown STT engine '{name}'. Available engines: {sorted(_REGISTRY)}."
        ) from exc
    return factory()


def preflight_engines(engines: "Iterable[StreamingEngine]") -> None:
    """Check every resolved engine is usable, before a device is opened or a
    session directory created. Raises `EngineNotReadyError`; returns `None`.

    **The ordering is the whole point.** `start` used to discover a missing
    `SONIOX_API_KEY` inside the STT worker thread, by which time it had already
    opened both audio devices and written `sessions/<id>/` with metadata. The
    operator got a traceback and an orphaned session directory that -- having
    no `closed_at` -- is byte-for-byte the shape of a recording that crashed
    mid-interview. Two bad outcomes from one missing environment variable, and
    the second one poisons the session corpus permanently.

    **`preflight` is optional and duck-typed, not added to the protocol.** The
    `fake` and `replay` engines need no credentials and define nothing; adding
    an abstract method would have forced two empty implementations and a
    benchmark-side protocol change to fix an `app`-side ordering bug.

    An engine is only checked ONCE even when several speakers resolved their
    own instance: the factories are the same class and the check reads process
    environment, so N calls can only ever produce N copies of one answer.
    """
    seen: set[type] = set()
    for engine in engines:
        preflight = getattr(engine, "preflight", None)
        if preflight is None or type(engine) in seen:
            continue
        seen.add(type(engine))
        try:
            preflight()
        except Exception as exc:  # noqa: BLE001 -- any vendor error becomes one named type
            # `str(exc)`, never the exception object: the message is written to
            # be read by the operator (it names the variable and where to read
            # about it) and chaining keeps the original for the log. The vendor
            # type is deliberately not named in the surfaced text -- it would
            # be the one piece of this the operator cannot act on.
            raise EngineNotReadyError(str(exc)) from exc


def _register_default_engines() -> None:
    from benchmark.engines.soniox import SonioxEngine
    from app.stt.fake import FakeStreamingEngine
    from app.stt.replay import ReplayStreamingEngine

    register_engine("soniox", SonioxEngine)
    register_engine("fake", FakeStreamingEngine)
    register_engine("replay", ReplayStreamingEngine)


_register_default_engines()


class StreamWorker:
    """Owns one `StreamingSession` (and therefore its socket) from exactly
    one thread. Engine-agnostic by construction -- it never imports a vendor
    module and works unchanged for any registered `StreamingEngine`.

    Survives a dead connection (real call, 2026-12-17). A websocket send into
    a stalled network path blocks with no limit, so a watchdog thread aborts
    any engine call in flight longer than `stall_s` (through the session's
    optional, duck-typed `abort()`, like `preflight`). Any engine error then
    reopens the session with backoff until `stop()`; the capture queue keeps
    dropping its oldest frames meanwhile. `failed` means "down right now":
    True from the break until a reopened session has run `recovery_confirm_s`
    without an error. One `stream-failure` event per outage, one
    `stream-recovered` when it is over."""

    def __init__(
        self,
        *,
        engine: StreamingEngine,
        frame_queue: "queue.Queue[CaptureFrame]",
        store: SessionStore,
        speaker: str,
        sample_rate: int,
        poll_timeout_s: float = 0.05,
        queue_get_timeout_s: float = 0.2,
        audio_writer: Optional[AudioWriter] = None,
        loop: Optional[asyncio.AbstractEventLoop] = None,
        broadcast: Optional[Callable[..., Awaitable[None]]] = None,
        segment_hook: Optional[Callable[[SegmentRecord], None]] = None,
        stall_s: float = config_mod.DEFAULT_STT_CALL_STALL_S,
        recovery_confirm_s: float = config_mod.DEFAULT_STT_RECOVERY_CONFIRM_S,
        recovery_unheard_s: float = config_mod.DEFAULT_STT_RECOVERY_UNHEARD_S,
        backoff: Optional[Callable[[int], float]] = None,
        frame_ms: int = config_mod.DEFAULT_FRAME_MS,
    ) -> None:
        self._engine = engine
        self._frame_queue = frame_queue
        self._store = store
        self._speaker = speaker
        self._sample_rate = sample_rate
        self._poll_timeout_s = poll_timeout_s
        self._queue_get_timeout_s = queue_get_timeout_s
        # Retention (phase_specification U3): fed the SAME frames the engine
        # consumes, including zero-filled idle frames, so the WAV's timeline
        # matches the transcript's. `None` when retention is off (the
        # default) -- `write()` is simply never called.
        self._audio_writer = audio_writer
        # Phase 3 thread->asyncio bridge (§P3). Both default to `None` so
        # this worker stays fully usable, unit-testable and unaware of any
        # server whenever no live view is being served.
        self._loop = loop
        self._broadcast = broadcast
        # Phase 4 (04-01-PLAN.md §C3): coach-agnostic by construction -- a
        # plain callable, never `app.coach` imported here. `None` for the
        # interviewee side and for every pre-Phase-4 caller.
        self._segment_hook = segment_hook
        self._stall_s = stall_s
        self._recovery_confirm_s = recovery_confirm_s
        # A reopened session the server has not answered yet (an engine that
        # can say so: `heard_from_server`) is only trusted after this long.
        self._recovery_unheard_s = recovery_unheard_s
        # One capture frame period: the timeline offset and the retained
        # audio's gap padding count periods (`seq`), never a frame's length,
        # which a resampler or a reopen's tail can make shorter.
        self._frame_s = frame_ms / 1000.0
        self._frame_bytes = int(round(sample_rate * self._frame_s)) * 2  # 16-bit mono
        self._last_seq: Optional[int] = None
        self._backoff = backoff or (lambda attempt: backoff_delay_s(
            attempt,
            base_ms=config_mod.DEFAULT_RECONNECT_BACKOFF_BASE_MS,
            cap_ms=config_mod.DEFAULT_RECONNECT_BACKOFF_CAP_MS,
        ))
        self._stop_event = threading.Event()
        # The watchdog's own stop, set only once the worker thread has exited:
        # stopping is exactly when a stuck send must still be cut.
        self._watch_stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._watchdog: Optional[threading.Thread] = None
        self._session = None
        self._last_audio_end_s = 0.0
        self._failed = False
        # The engine call in flight: (session, monotonic start), or None.
        # Written by the worker thread, read by the watchdog; a tuple swap is
        # atomic, so the watchdog never sees a start paired with the wrong session.
        self._in_flight: "Optional[tuple[object, float]]" = None
        # Outage bookkeeping (worker thread only).
        self._down_since: Optional[float] = None
        self._attempts = 0
        self._session_opened_at: Optional[float] = None
        # The timeline across sessions: each session's engine clock starts at
        # 0, so its segments are shifted by where its first frame sits on the
        # capture clock (`seq` counts frame periods and never skips, dropped
        # frames included), relative to the very first frame sent.
        self._first_seq: Optional[int] = None
        self._session_offset_s: Optional[float] = 0.0

    @property
    def failed(self) -> bool:
        return self._failed

    def start(self) -> None:
        self._session = self._engine.open_session(sample_rate=self._sample_rate, label=self._speaker)
        self._session_opened_at = time.monotonic()
        self._stop_event.clear()
        self._watch_stop.clear()
        self._thread = threading.Thread(target=self._run, name=f"stt-{self._speaker}", daemon=True)
        self._thread.start()
        self._watchdog = threading.Thread(
            target=self._watch, name=f"stt-watch-{self._speaker}", daemon=True,
        )
        self._watchdog.start()

    def request_stop(self) -> None:
        """Asks the worker to stop without waiting. Lets a caller ask every
        worker first and join them after, so their waits overlap instead of
        adding up past the overlay's 20 s kill. The watchdog keeps watching
        until the worker has exited, on the tighter `STOP_STALL_S` limit: a
        send stuck at stop time is cut in seconds, while a healthy call in
        flight is left alone (cutting it would cost the transcript's tail)."""
        self._stop_event.set()

    def stop(self) -> None:
        self.request_stop()
        if self._thread is not None:
            self._thread.join(timeout=15.0)
            self._thread = None
        self._watch_stop.set()
        if self._watchdog is not None:
            self._watchdog.join(timeout=2.0)
            self._watchdog = None

    # --- the worker thread --------------------------------------------------

    def _run(self) -> None:
        while not self._stop_event.is_set():
            try:
                if self._session is None:
                    self._session = self._engine.open_session(
                        sample_rate=self._sample_rate, label=self._speaker,
                    )
                    self._session_opened_at = time.monotonic()
                    self._session_offset_s = None  # set by this session's first frame
                    logger.info("stream reopened speaker=%s attempt=%d", self._speaker, self._attempts)
                self._pump()
                self._finish()
                return
            except Exception as exc:  # noqa: BLE001 -- confine this stream's failure to itself;
                # never let one engine's exception kill the process (T2, T-02-14,
                # OPS-05). Recorded as a named event, never swallowed silently.
                self._on_break(exc)
            if self._stop_event.wait(self._backoff(self._attempts)):
                return

    def _pump(self) -> None:
        while not self._stop_event.is_set():
            try:
                frame = self._frame_queue.get(timeout=self._queue_get_timeout_s)
            except queue.Empty:
                self._confirm_recovery()
                continue
            self._send_and_poll(frame)
            self._confirm_recovery()

    def _finish(self) -> None:
        # Drain whatever is left in the queue without blocking, then close.
        while True:
            try:
                frame = self._frame_queue.get_nowait()
            except queue.Empty:
                break
            self._send_and_poll(frame)
        # NOT under the watchdog: close waits for the engine's last words on
        # its own bounded timeouts, and that wait can exceed `stall_s`.
        for segment in self._session.close():
            self._persist(segment)

    def _on_break(self, exc: Exception) -> None:
        session, self._session = self._session, None
        self._in_flight = None
        if session is not None:
            self._salvage(session)
            self._discard(session)
        self._attempts += 1
        logger.error(
            "stream worker failed speaker=%s error_type=%s attempt=%d",
            self._speaker, type(exc).__name__, self._attempts,
        )
        if self._down_since is not None:
            return  # still the same outage: one event, not one per attempt
        self._down_since = time.monotonic()
        self._failed = True
        self._store.append_event(
            event="stream-failure",
            speaker=self._speaker,
            detail={"error_type": type(exc).__name__, "message": str(exc)},
        )

    def _salvage(self, session: object) -> None:
        """Keeps what a broken session was still holding (a diarized turn
        waits for the next gap), through its optional network-free `salvage`.
        Placed on the broken session's own offset, before it is reset."""
        salvage = getattr(session, "salvage", None)
        if salvage is None:
            return
        try:
            held = tuple(salvage())
        except Exception as exc:  # noqa: BLE001 -- a broken session may not even give this up
            logger.warning("stream salvage failed speaker=%s error_type=%s", self._speaker, type(exc).__name__)
            return
        for segment in held:
            self._persist(segment)

    def _discard(self, session: object) -> None:
        """Best effort: the session is already broken, so its own close may
        raise or block; `abort` first cuts the socket where an engine has one."""
        for name in ("abort", "close"):
            method = getattr(session, name, None)
            if method is None:
                continue
            try:
                method()
            except Exception:  # noqa: BLE001 -- the session is gone either way
                pass
            if name == "abort":
                return

    def _confirm_recovery(self) -> None:
        if self._down_since is None or self._session_opened_at is None:
            return
        open_s = time.monotonic() - self._session_opened_at
        if open_s < self._recovery_confirm_s:
            return
        # A half-dead path takes sends into the kernel buffer for a while, so
        # time alone does not prove the line is back: an engine that can tell
        # must have heard from the server, or the session must have run long
        # past the stall limit without an error.
        if getattr(self._session, "heard_from_server", True) is False and open_s < self._recovery_unheard_s:
            return
        down_s = round(time.monotonic() - self._down_since, 1)
        attempts, self._attempts = self._attempts, 0
        self._down_since = None
        self._failed = False
        logger.warning("stream recovered speaker=%s down_s=%.1f attempts=%d", self._speaker, down_s, attempts)
        self._store.append_event(
            event="stream-recovered",
            speaker=self._speaker,
            detail={"down_s": down_s, "attempts": attempts},
        )

    def _call(self, method: Callable, *args):
        """Runs one engine call with its start stamped for the watchdog."""
        self._in_flight = (self._session, time.monotonic())
        try:
            return method(*args)
        finally:
            self._in_flight = None

    def _send_and_poll(self, frame: CaptureFrame) -> None:
        if frame.pcm16:
            self._mark_offset(frame)
            self._call(self._session.send_audio, frame.pcm16)
            self._retain(frame)
        # Only the engine call is timed: persisting (an fsync'd append, the
        # segment hook, the broadcast) is ours and must never read as a
        # stuck socket.
        for segment in self._call(self._session.poll, self._poll_timeout_s):
            self._persist(segment)

    def _mark_offset(self, frame: CaptureFrame) -> None:
        if self._first_seq is None:
            self._first_seq = frame.seq
        if self._session_offset_s is None:
            self._session_offset_s = (frame.seq - self._first_seq) * self._frame_s

    def _retain(self, frame: CaptureFrame) -> None:
        """Retention promises the WAV's timeline matches the transcript's:
        frames never sent (dropped, or lost in an outage) are written as
        silence first, so the audio after a gap still lines up."""
        last, self._last_seq = self._last_seq, frame.seq
        if self._audio_writer is None:
            return
        if last is not None and frame.seq > last + 1:
            self._audio_writer.write(b"\x00" * (self._frame_bytes * (frame.seq - last - 1)))
        self._audio_writer.write(frame.pcm16)

    # --- the watchdog thread ------------------------------------------------

    def _limit_s(self) -> float:
        if self._stop_event.is_set():
            return min(self._stall_s, STOP_STALL_S)
        return self._stall_s

    def _watch(self) -> None:
        interval = max(0.05, min(0.5, self._stall_s / 4))
        while not self._watch_stop.wait(interval):
            in_flight = self._in_flight
            if in_flight is None or time.monotonic() - in_flight[1] < self._limit_s():
                continue
            # Checked again right before acting: a call that returned between
            # the two reads is healthy and must not be cut.
            if self._in_flight is not in_flight:
                continue
            logger.error("stream call stuck speaker=%s stuck_s=%.1f",
                         self._speaker, time.monotonic() - in_flight[1])
            self._abort(in_flight[0], reason="stuck")
            # Once per stuck call (logged once, even when the engine has no
            # abort): the worker clears `_in_flight` when the call returns.
            while self._in_flight is in_flight and not self._watch_stop.wait(interval):
                pass

    def _abort(self, session: object, *, reason: str) -> None:
        abort = getattr(session, "abort", None)
        if abort is None:
            logger.error("stream call cannot be aborted speaker=%s reason=%s", self._speaker, reason)
            return
        try:
            abort()
        except Exception as exc:  # noqa: BLE001 -- the caller must outlive one bad abort
            logger.error("stream abort failed speaker=%s error_type=%s", self._speaker, type(exc).__name__)

    def _persist(self, segment: Segment) -> None:
        # ⚠️ THIS is the fabrication every downstream module routes around.
        # `Segment` (benchmark/engines/base.py) carries `audio_end_s` and no
        # start, so there is nothing real to record and this tiles the field from
        # the same speaker's previous end. It is written because
        # `SegmentRecord` requires a float, NOT because it means anything: the
        # gap it spans is that speaker's silence. Gate 35 fails the build on
        # any read. A real start time has to come from the engine contract
        # first; there is no cleverer sum available downstream.
        segment = self._on_capture_clock(segment)
        audio_start_s = self._last_audio_end_s
        self._last_audio_end_s = segment.audio_end_s
        speaker = self._speaker
        record = self._store.append_segment(
            speaker=speaker,
            text=segment.text,
            audio_start_s=audio_start_s,
            audio_end_s=segment.audio_end_s,
            ready_wall_s=segment.ready_wall_s,
            detected_language=segment.detected_language,
            engine=self._engine.name,
        )
        # Never logs segment.text -- only its length (S7, T-02-05).
        logger.debug(
            "worker persisted segment speaker=%s text_len=%d audio_end_s=%.2f "
            "language=%s engine=%s",
            speaker, len(segment.text), segment.audio_end_s,
            segment.detected_language, self._engine.name,
        )
        # Phase 3 bridge (§P3): schedule-and-forget onto the loop thread.
        # NEVER call .result() here -- that would block THIS thread (a
        # real-time STT worker) until a possibly-dead browser's send()
        # completes. The done-callback records failure without ever making
        # this thread wait for it.
        if self._loop is not None and self._broadcast is not None:
            future = asyncio.run_coroutine_threadsafe(self._broadcast(record), self._loop)
            future.add_done_callback(self._log_broadcast_failure)

        # Phase 4 (04-01-PLAN.md §C3): called SYNCHRONOUSLY, on purpose --
        # the hook (in production, `CoverageDetector.submit`) must itself be
        # an enqueue-and-return, never a network call, so this stays fast.
        # Wrapped so a raising hook can never kill this real-time STT thread.
        if self._segment_hook is not None:
            try:
                self._segment_hook(record)
            except Exception as exc:  # noqa: BLE001 -- one hook failure must never take down STT
                logger.error(
                    "segment hook failed speaker=%s error_type=%s", self._speaker, type(exc).__name__,
                )

    def _on_capture_clock(self, segment: Segment) -> Segment:
        """The segment moved from its session's clock to the call's. A
        session with no frame sent yet takes the last end, so order holds."""
        offset = self._session_offset_s
        if offset is None:
            offset = self._last_audio_end_s
        if not offset:
            return segment
        speech_start = segment.speech_start_s
        # `ready_wall_s` restarts with the session too: moved by the same
        # amount, so latency (ready minus end) stays the engine's real one.
        return dataclasses.replace(
            segment,
            audio_end_s=segment.audio_end_s + offset,
            ready_wall_s=segment.ready_wall_s + offset,
            speech_start_s=None if speech_start is None else speech_start + offset,
        )

    def _log_broadcast_failure(self, future: "concurrent.futures.Future") -> None:
        try:
            exc = future.exception()
        except concurrent.futures.CancelledError:
            return
        if exc is not None:
            # Never logs record.text -- error_type only (S7, OPS-05: a
            # broadcast failure must be visible, never silently swallowed).
            logger.error(
                "broadcast failed speaker=%s error_type=%s", self._speaker, type(exc).__name__,
            )
            self._store.append_event(
                event="broadcast-failure",
                speaker=self._speaker,
                detail={"error_type": type(exc).__name__},
            )
