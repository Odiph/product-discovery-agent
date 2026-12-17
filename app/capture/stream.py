"""The phase_specification S3 pacer and S5 capture thread. One bounded queue
per stream is the seam that makes a slow engine structurally unable to stall
capture (S5, T-02-07) -- this module never touches the network.

Every `frame_ms` period, exactly one frame is emitted: device samples when
`get_read_available()` reports at least a frame's worth, zero-fill otherwise,
tagged `real` or `synthesized`. It never asks the device for more samples
than it reports available, which is what makes a blocking read structurally
impossible rather than merely unlikely (the pyaudio_portaudio #20 gotcha this
mitigates: a blocking PyAudio read can hang the stream). This is the AUDIO-04
mitigation, the mechanism a streaming vendor needs to detect end-of-utterance
during natural pauses, and what keeps the audio clock and session wall clock
aligned for a meaningful latency number (phase_specification S3).

No STT vendor is ever named in this module's executable code (STT-03).
"""

from __future__ import annotations

import logging
import queue
import threading
import time
from dataclasses import dataclass
from typing import Literal, Optional

import numpy as np

from benchmark.audio import LivePCMResampler
from app.capture.devices import DeviceInfo, DeviceOpenError, open_capture_stream
from app.capture.levels import RecentLevel

logger = logging.getLogger(__name__)

# One overflow line per interval per stream, however fast frames are dropped.
DROP_LOG_INTERVAL_S = 10.0

FrameKind = Literal["real", "synthesized"]
_SAMPLE_WIDTH_BYTES = 2  # paInt16


@dataclass(frozen=True)
class CaptureFrame:
    """One paced frame (S3): resampled 16 kHz mono PCM16, whether it came
    from the device or was zero-filled. `seq` is a monotonic frame index that
    never skips -- it counts frame *periods* on the pacer clock, not bytes."""

    seq: int
    pcm16: bytes
    kind: FrameKind
    captured_monotonic: float


@dataclass
class CaptureHealth:
    """Truthful, live state a supervisor can poll without touching the queue.
    Nothing consumes this yet -- plan 02-02 turns it into visible events --
    but it must be accurate now (phase_specification S5)."""

    last_real_audio_monotonic: Optional[float] = None
    # Last REAL frame with any non-zero sample. 2026-08-17: a side delivered
    # all-zero buffers all interview; "real" alone could not tell. Never reset
    # on reopen -- the follower records when a switch happened.
    last_nonzero_audio_monotonic: Optional[float] = None
    consecutive_synthesized_frames: int = 0
    dropped_frame_count: int = 0
    queue_depth: int = 0


class CaptureStream:
    """Owns one PortAudio input stream (mic or loopback). Runs its own thread;
    paces frames on a real wall clock (S3), resamples to 16 kHz mono PCM16
    (S4), and pushes onto a bounded queue (S5). Never blocks on anything but
    its own frame clock."""

    def __init__(
        self,
        pyaudio_module,
        pa,
        device: DeviceInfo,
        *,
        target_sample_rate: int,
        frame_ms: int,
        queue_max_seconds: float,
        label: str = "",
    ) -> None:
        self._pyaudio_module = pyaudio_module
        self._pa = pa
        self._device = device
        self._target_sample_rate = target_sample_rate
        self._frame_ms = frame_ms
        self._label = label
        queue_max_frames = max(1, int(queue_max_seconds * 1000 / frame_ms))
        self.queue: "queue.Queue[CaptureFrame]" = queue.Queue(maxsize=queue_max_frames)
        self.health = CaptureHealth()
        # Overflow reporting (2026-12-17): the first drop is logged at once,
        # then one summary per `DROP_LOG_INTERVAL_S`; the count stays exact.
        # A per-frame WARNING made a 15 MB log out of one dead STT stream.
        self._clock = time.monotonic
        self._last_drop_log_at: Optional[float] = None
        # The live level probe. Read by the status poller to tell "this side
        # has gone silent because it is broken" apart from "this side has gone
        # silent because nobody is talking" -- see `app/session/feed_watch.py`.
        # A fresh one per OPEN (start, reopen, resume), like the resampler:
        # the device follower reads it as proof that a NEW device is hearing,
        # and the last device's speech must not vouch for it (task 6).
        self._recent_level = RecentLevel()
        self._resampler = LivePCMResampler(target_rate=target_sample_rate)
        self._stream = None
        # True while a PortAudio reload has the native stream closed. The
        # pacing thread keeps running and keeps emitting synthesized frames.
        self._suspended = False
        self._thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()
        self._dead_event = threading.Event()
        # Why the capture thread stopped on its own, or `None` -- the
        # exception's TYPE only, like every other failure this program records.
        self._failure: Optional[str] = None
        self._stream_lock = threading.Lock()
        # Successful opens (start, reopen, resume). The device follower reads
        # it to see a NEW stream it did not open itself: the operator's off and
        # on inside one of its ticks never shows in `mic_is_on()` (2026-12-01).
        self._open_count = 0
        self._seq = 0
        self._native_frames_per_period = max(
            1, int(device.native_sample_rate * frame_ms / 1000)
        )

    @property
    def device(self) -> DeviceInfo:
        return self._device

    @property
    def is_dead(self) -> bool:
        return self._dead_event.is_set()

    @property
    def open_count(self) -> int:
        """How many times a native stream has been opened. Only ever grows."""
        return self._open_count

    @property
    def is_suspended(self) -> bool:
        return self._suspended

    @property
    def is_running(self) -> bool:
        """True while a capture thread is alive and not marked dead -- the
        capture's own answer to "does a PortAudio reload need to suspend and
        resume me, or only hand me the new instance?"."""
        thread = self._thread
        return thread is not None and thread.is_alive() and not self.is_dead

    @property
    def failure(self) -> Optional[str]:
        """The exception type that ended the capture thread, or `None` if it
        has not died of one (a failed re-open marks a stream dead without one)."""
        return self._failure

    def start(self, device: Optional[DeviceInfo] = None) -> None:
        """Opens the device and starts the capture thread. Called once at
        session start and again for every "mic on" after a "mic off", so each
        call must begin a NEW stream rather than resume the last one.

        `device`, when given, is opened INSTEAD of the one this stream last
        held: the operator's "mic on" after a capture failure resolves the
        device afresh (`MicrophoneToggle`), because the last one is the device
        that just failed. The stream adopts it only once it has OPENED, so a
        failed attempt leaves the record of the last device untouched, like a
        failed `reopen`."""
        target = device if device is not None else self._device
        native_frames = max(1, int(target.native_sample_rate * self._frame_ms / 1000))
        stream = open_capture_stream(
            self._pyaudio_module,
            self._pa,
            target,
            frames_per_buffer=native_frames,
        )
        with self._stream_lock:
            self._stream = stream
            self._device = target
            self._native_frames_per_period = native_frames
            self._suspended = False
            # A fresh resampler per OPEN, never a reused one. `stop()` flushes
            # the old one with `resample(None)`, which ENDS the PyAV filter
            # graph's stream; the next `resample(frame)` on it raises EOFError.
            # Reusing it is what killed the interviewer thread on "mic off"
            # then "mic on" (2026-11-30): the toggle reported on, and the
            # operator's side of the call was silent from then on. Phase
            # continuity (S4) is a property of ONE open stream, and a stream
            # that is never toggled still uses one resampler for its life.
            self._resampler = LivePCMResampler(target_rate=self._target_sample_rate)
            self._recent_level = RecentLevel()
            self._open_count += 1
        # A stream that died is started again only on an explicit request
        # (the operator's "mic on"), and that is a fresh attempt.
        self._dead_event.clear()
        self._failure = None
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._run, name=f"capture-{self._label or self._device.index}", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        self._suspended = False
        if self._thread is not None:
            self._thread.join(timeout=5.0)
            self._thread = None
        if self._stream is not None:
            try:
                self._stream.stop_stream()
                self._stream.close()
            finally:
                self._stream = None
        try:
            tail = self._resampler.flush()
        except Exception as exc:  # noqa: BLE001 -- a thread that died mid-resample may leave it unusable
            logger.warning(
                "capture resampler flush failed speaker=%s error_type=%s",
                self._label, type(exc).__name__,
            )
            tail = b""
        if tail:
            self._enqueue(CaptureFrame(seq=self._seq, pcm16=tail, kind="real", captured_monotonic=time.monotonic()))
            self._seq += 1

    def reopen(self, new_device: DeviceInfo) -> None:
        """Close the current native stream and open a new one against
        `new_device`, reusing the SAME PyAudio instance passed at
        construction (phase_specification S13) -- never reconstructs the
        API, only the stream. Exactly one attempt; the caller
        (`StreamSupervisor`) decides what a failure means and records the
        outcome. The new stream is opened BEFORE the old one is torn down,
        so a failed reopen leaves the prior stream reference untouched.
        Thread-safe against the capture thread's own frame-emission loop via
        `_stream_lock`."""
        if self._suspended:
            # Mid-reload the stored PyAudio is terminated or about to be; the
            # reload's own `resume` is the only thing that may open a stream.
            raise DeviceOpenError("capture is suspended for a reload")
        native_frames = max(1, int(new_device.native_sample_rate * self._frame_ms / 1000))
        new_stream = open_capture_stream(
            self._pyaudio_module, self._pa, new_device, frames_per_buffer=native_frames,
        )  # DeviceOpenError propagates to the caller on failure
        with self._stream_lock:
            old_stream = self._stream
            self._stream = new_stream
            self._device = new_device
            self._native_frames_per_period = native_frames
            self._resampler = LivePCMResampler(target_rate=self._target_sample_rate)
            self._recent_level = RecentLevel()
            self.health.consecutive_synthesized_frames = 0
            self._open_count += 1
        if old_stream is not None:
            try:
                old_stream.stop_stream()
                old_stream.close()
            except Exception:  # noqa: BLE001 -- best-effort close of the superseded stream
                pass

    def adopt_pa(self, pa) -> None:
        """Takes the PyAudio instance a reload built, WITHOUT opening anything.
        A capture that is not running (the operator's mic is off) is not
        resumed by a reload, but its next `start()` must open against the live
        PortAudio, not the terminated one."""
        with self._stream_lock:
            self._pa = pa

    def suspend(self) -> None:
        """Closes the native stream so PortAudio can be terminated, while the
        pacing thread keeps emitting synthesized frames on the SAME clock --
        downstream audio-time accounting (S4/S6) must not see a gap. The
        stream is taken out under the lock and closed outside it, so a frame
        in flight never touches a closed stream."""
        with self._stream_lock:
            old_stream = self._stream
            self._stream = None
            self._suspended = True
        if old_stream is not None:
            try:
                old_stream.stop_stream()
                old_stream.close()
            except Exception as exc:  # noqa: BLE001 -- the instance is about to be terminated anyway
                logger.warning(
                    "capture suspend close failed speaker=%s error_type=%s",
                    self._label, type(exc).__name__,
                )

    def resume(self, pa, device: DeviceInfo) -> None:
        """Opens `device` on the NEW PyAudio `pa` and ends the suspension.
        Opens first and swaps under the lock, like `reopen`, so a failure
        leaves the capture suspended (still pacing synthesized frames) and
        raises DeviceOpenError for the caller to decide. A fresh resampler,
        for the same reason as in `start()`."""
        native_frames = max(1, int(device.native_sample_rate * self._frame_ms / 1000))
        new_stream = open_capture_stream(
            self._pyaudio_module, pa, device, frames_per_buffer=native_frames,
        )
        with self._stream_lock:
            replaced = self._stream
            self._pa = pa
            self._stream = new_stream
            self._device = device
            self._native_frames_per_period = native_frames
            self._resampler = LivePCMResampler(target_rate=self._target_sample_rate)
            self._recent_level = RecentLevel()
            self.health.consecutive_synthesized_frames = 0
            self._suspended = False
            self._open_count += 1
        if replaced is not None:
            try:
                replaced.stop_stream()
                replaced.close()
            except Exception:  # noqa: BLE001 -- best-effort close of the superseded stream
                pass

    def mark_dead(self) -> None:
        """Called by the supervisor after a failed reopen attempt: stops the
        capture thread's loop (it exits cleanly on its next iteration) so a
        stream against a device that is genuinely gone stops trying to read
        from it, without crashing the process or the other stream
        (T-02-13)."""
        self._dead_event.set()

    def _run(self) -> None:
        """The capture thread. An exception here used to end the thread with a
        traceback on stderr and NOTHING else: `is_dead` stayed False, so the
        status banner, the supervisor and the overlay's MIC ON all went on
        describing a stream that no longer existed. Now it is caught, named,
        and the stream is marked dead -- which the supervisor turns into a
        durable `dead` event and the status poller into a failed status."""
        try:
            self._pace_frames()
        except Exception as exc:  # noqa: BLE001 -- a dead thread must say so, not vanish
            self._failure = type(exc).__name__
            logger.error(
                "capture thread stopped speaker=%s error_type=%s",
                self._label, self._failure, exc_info=True,
            )
            self._dead_event.set()

    def _pace_frames(self) -> None:
        period_s = self._frame_ms / 1000.0
        next_deadline = time.monotonic() + period_s
        while not self._stop_event.is_set() and not self._dead_event.is_set():
            sleep_s = next_deadline - time.monotonic()
            if sleep_s > 0:
                time.sleep(sleep_s)
            else:
                # Behind schedule (system stall, slow resample). Re-anchor
                # rather than spin trying to catch up -- a caught-up clock
                # that lies about being on time is worse than a clock that
                # admits it slipped.
                next_deadline = time.monotonic()
            self._emit_one_frame()
            next_deadline += period_s
            # Waiting BEFORE every emission -- including frame 0 -- matters
            # for more than pacing: each frame's audio-duration accounting
            # (S4/S6, StreamWorker/StreamingSession) assumes cumulative bytes
            # sent tracks cumulative real wall time 1:1. Emitting frame 0
            # immediately (no wait) would credit it a full `period_s` of
            # "elapsed audio" while zero real time had passed, permanently
            # skewing every downstream `audio_end_s` ahead of `ready_wall_s`
            # by one frame period -- discovered live: it made every measured
            # latency clamp to zero (STT-04 requires a MEASURED latency).
            # Waiting first also gives the device a full period to accumulate
            # real samples before frame 0's `get_read_available()` check,
            # making frame 0 more likely to be `real` on a freshly-opened
            # stream instead of `synthesized`.

    def _emit_one_frame(self) -> None:
        # The lock is held across the availability check AND the read, so
        # `suspend()`/`reopen()` (which close or swap the native stream under
        # the same lock) can never close a stream while a frame is reading
        # it: in Python that is an IOError that kills the capture, natively
        # PortAudio drops the GIL inside the read. The read only asks for
        # frames already reported available, so the hold is bounded.
        # Resampling happens OUTSIDE the lock.
        with self._stream_lock:
            stream = self._stream
            device = self._device
            resampler = self._resampler
            level = self._recent_level
            native_frames = self._native_frames_per_period
            # A suspended capture (PortAudio reload in progress) has no
            # stream and touches no PortAudio object: it is a frame with
            # nothing available.
            available = stream.get_read_available() if stream is not None else 0
            now = time.monotonic()
            if stream is not None and available >= native_frames:
                raw = stream.read(native_frames, exception_on_overflow=False)
                kind: FrameKind = "real"
            else:
                raw = None
                kind = "synthesized"
        if kind == "real":
            self.health.last_real_audio_monotonic = now
            self.health.consecutive_synthesized_frames = 0
            if np.frombuffer(raw, dtype=np.int16).any():
                self.health.last_nonzero_audio_monotonic = now
            # Only REAL frames are measured. A synthesized frame is the
            # ABSENCE of audio, not a measurement of it, and pushing its zeros
            # would let a stream that has stopped delivering read as a quiet
            # room -- which is the one reading `feed_watch` treats as innocent.
            level.push(raw, at_s=now)
        else:
            raw = b"\x00" * (native_frames * device.channels * _SAMPLE_WIDTH_BYTES)
            self.health.consecutive_synthesized_frames += 1

        pcm16 = resampler.push(
            raw, source_rate=device.native_sample_rate, source_channels=device.channels
        )
        frame = CaptureFrame(seq=self._seq, pcm16=pcm16, kind=kind, captured_monotonic=now)
        self._seq += 1
        self._enqueue(frame)
        self.health.queue_depth = self.queue.qsize()

    def recent_peak_dbfs(
        self, *, at_s: "Optional[float]" = None, within_s: "Optional[float]" = None,
    ) -> "Optional[float]":
        """The loudest real audio this stream has carried recently, or `None`
        if it has carried none to measure. Safe to call from the poller
        thread: the probe is append-and-trim over a deque, and a read that
        races a push sees either the frame or not, never a torn value."""
        return self._recent_level.peak_dbfs(
            at_s=time.monotonic() if at_s is None else at_s, within_s=within_s,
        )

    def _enqueue(self, frame: CaptureFrame) -> None:
        try:
            self.queue.put_nowait(frame)
            return
        except queue.Full:
            pass
        # Overflow: drop the oldest, count it, and record that it happened --
        # never a silent drop (OPS-05, S5, T-02-07).
        try:
            self.queue.get_nowait()
        except queue.Empty:
            pass
        self.health.dropped_frame_count += 1
        now = self._clock()
        if self._last_drop_log_at is None or now - self._last_drop_log_at >= DROP_LOG_INTERVAL_S:
            self._last_drop_log_at = now
            logger.warning(
                "capture queue overflow, dropping oldest frames speaker=%s total_dropped=%d",
                self._label, self.health.dropped_frame_count,
            )
        try:
            self.queue.put_nowait(frame)
        except queue.Full:
            pass  # a concurrent consumer drained it first; the next frame will succeed
