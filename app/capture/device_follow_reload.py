"""The follower's PortAudio reload: switching one side to a device the current
PortAudio has never listed (`app/capture/reload.py` does the rebuild itself).

What this adds on top: every side is re-resolved by name in the NEW table (the
side that is not switching re-opens the device it had), and if even the new
table cannot map the target, the switching side re-opens its OLD device rather
than dying; the caller records that as a failed switch.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import Any, Callable, Mapping, Optional

from app.capture.device_follow_sides import portaudio_matches, same_device
from app.capture.devices import DeviceInfo, display_name, resolve_render_device_by_name
from app.capture.follow import REASON_AMBIGUOUS
from app.capture.input_health import SPEAKER_INTERVIEWEE
from app.capture.reload import ReloadResult, reload_portaudio
from app.capture.system_audio import Endpoint

REASON_NOT_FOUND = "not-found"


class ReloadTimeout(Exception):
    """The reload thread did not finish in time; it may still be running.
    `thread` is that thread when the runner knows it (None: never finishes)."""

    def __init__(self, message: str, thread: Optional[threading.Thread] = None) -> None:
        super().__init__(message)
        self.thread = thread


def run_on_fresh_thread(job: Callable[[], None], *, timeout_s: float = 10.0) -> None:
    """Runs `job` on a new thread and waits up to `timeout_s`, re-raising its
    Exception (a BaseException only ends that thread; the caller sees no
    result). ReloadTimeout when it has not finished: a hung PortAudio must not
    hold the follower, or the mic toggle waiting on the same lock, forever.

    The follower's own thread reads Core Audio and stays COM-initialised
    (MTA) for life; a reload on a fresh thread with no apartment of ours is
    the variant the hardware spike proved (ruling R6)."""
    errors: list[Exception] = []

    def body() -> None:
        try:
            job()
        except Exception as exc:  # noqa: BLE001 -- handed back to the caller
            errors.append(exc)

    thread = threading.Thread(target=body, name="portaudio-reload", daemon=True)
    thread.start()
    thread.join(timeout_s)
    if thread.is_alive():
        raise ReloadTimeout(f"PortAudio reload still running after {timeout_s:.0f} s", thread)
    if errors:
        raise errors[0]


@dataclass(frozen=True)
class FollowReload:
    result: ReloadResult
    unmapped: Optional[str]   # why the new table could not map the target, or None


class PendingReload:
    """A reload that outlived its timeout, still running on its own thread.
    The follower checks `done` each tick and adopts `outcome()` when it is."""

    def __init__(self, thread: Optional[threading.Thread], holder: dict, unmapped: dict) -> None:
        self._thread = thread
        self._holder = holder
        self._unmapped = unmapped

    @property
    def done(self) -> bool:
        return self._thread is not None and not self._thread.is_alive()

    def outcome(self) -> FollowReload:
        """The late result; raises what the reload raised (or RuntimeError)."""
        if "error" in self._holder:
            raise self._holder["error"]
        if "result" not in self._holder:
            raise RuntimeError("the PortAudio reload ended without a result")
        return FollowReload(result=self._holder["result"], unmapped=self._unmapped.get("unmapped"))


class ReloadStillRunning(ReloadTimeout):
    def __init__(self, pending: PendingReload) -> None:
        super().__init__("PortAudio reload still running")
        self.pending = pending


def reload_to(*, pyaudio_module: Any, pa: Any, construct: Callable[[], Any],
              captures: Mapping[str, Any], keepalive: Optional[Any],
              run_reload: Callable[[Callable[[], None]], None],
              speaker: str, endpoint: Endpoint) -> FollowReload:
    """Rebuilds PortAudio on `run_reload`'s thread. Raises what
    `reload_portaudio` raises (a failed construct), or ReloadStillRunning
    carrying the pending reload when the runner timed out."""
    old = captures[speaker].device
    outcome: dict[str, str] = {}

    def switching_target(new_pa) -> DeviceInfo:
        found = portaudio_matches(pyaudio_module, new_pa, endpoint)
        if len(found) == 1:
            return found[0]
        outcome["unmapped"] = REASON_AMBIGUOUS if found else REASON_NOT_FOUND
        return same_device(pyaudio_module, new_pa, old)

    targets = {side: (switching_target if side == speaker
                      else (lambda new_pa, d=cap.device: same_device(pyaudio_module, new_pa, d)))
               for side, cap in captures.items()}
    call = captures.get(SPEAKER_INTERVIEWEE)
    keepalive_target = None
    if keepalive is not None and call is not None:
        # Called after the captures resumed: the call side's device is the new one.
        def keepalive_target(new_pa) -> DeviceInfo:
            return resolve_render_device_by_name(pyaudio_module, new_pa, display_name(call.device))

    holder: dict[str, Any] = {}

    def job() -> None:
        try:
            holder["result"] = reload_portaudio(
                pa=pa, construct=construct, captures=captures, targets=targets,
                keepalive=keepalive, keepalive_target=keepalive_target)
        except Exception as exc:  # noqa: BLE001 -- kept for a late outcome(), then re-raised
            holder["error"] = exc
            raise

    pending = PendingReload(None, holder, outcome)
    try:
        run_reload(job)
    except ReloadTimeout as exc:
        raise ReloadStillRunning(PendingReload(exc.thread, holder, outcome)) from exc
    return pending.outcome()
