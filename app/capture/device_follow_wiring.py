"""How `start` (`app/main.py::_async_main`) wires the device follower.

Each piece is one decision the interview makes about the follower, kept out of
the 3500-line `main.py` so it can be tested on its own:

- `PendingEvents`: the follower is built, and resolves the session-start
  devices, BEFORE the session store exists (ruling R3; the store is opened
  after the self-test, so a run that will not start leaves no directory). What
  it records meanwhile is held and written once the store opens.
- `open_follower` / `start_follower`: Windows' device watch may be missing.
  Then the interview runs exactly today's path, and says so ONCE: a console
  warning, one `device-watch-unavailable` event and one `[device-state]` line
  with status `unavailable` for the overlay's standing warning.
- `supervisor_device_resolver`: with the follower running, the follower owns
  device changes and the supervisor keeps only idle/lag/drops/dead.
- `keepalive_render_device`: with the follower, the keep-alive renders on the
  call side's own output, not the PortAudio default, and moves with it.
- `restart_call_side`: what the follower's `restart_side` does for the call
  side (the mic side goes through `MicrophoneToggle.restart_for_follower`).

Every later use of PortAudio reads `pa_ref.pa` at that moment: a reload
replaces it, and a closure holding the first instance would hold a terminated
PortAudio.
"""

from __future__ import annotations

import logging
import threading
from typing import AbstractSet, Any, Callable, Optional

from app.capture.device_follow_report import MODE_PINNED, MODE_SYSTEM, FollowReporter
from app.capture.device_follow_sides import WIRE_SIDE
from app.capture.device_follower import EVENT_DEVICE_WATCH_UNAVAILABLE, DeviceFollower, PaRef
from app.capture.devices import (
    DeviceInfo,
    DeviceOpenError,
    display_name,
    resolve_default_render_device,
    resolve_render_device_by_name,
)
from app.capture.input_health import STATUS_UNAVAILABLE
from app.capture.system_audio import SystemAudio, SystemAudioUnavailable
from app.control import device_state_line

logger = logging.getLogger(__name__)

WATCH_UNAVAILABLE_CONSOLE = (
    "WARNING: Windows device watching is unavailable ({reason}): this interview's "
    "devices will not follow Windows."
)


class PendingEvents:
    """A store stand-in that holds events until the real store opens, then
    writes them (in order) and forwards everything after."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._held: list[tuple[str, Optional[str], Optional[dict]]] = []
        self._store = None

    def append_event(self, *, event: str, speaker: Optional[str] = None,
                     detail: Optional[dict] = None) -> None:
        with self._lock:
            if self._store is None:
                self._held.append((event, speaker, detail))
                return
            store = self._store
        store.append_event(event=event, speaker=speaker, detail=detail)

    def bind(self, store) -> None:
        with self._lock:
            held, self._held = self._held, []
            for event, speaker, detail in held:
                store.append_event(event=event, speaker=speaker, detail=detail)
            self._store = store


def report_watch_unavailable(*, reason: str, store, emit: Callable[[str], None],
                             console: Callable[[str], None], side: str,
                             pinned: AbstractSet[str], record: bool = True) -> None:
    """Said once, for the whole interview. `side` is the side the line is
    filed under (the overlay shows one standing warning, not one per side).
    `record=False` when `DeviceFollower.start()` has already recorded it."""
    logger.warning("device watch unavailable reason=%s", reason)
    if record:
        FollowReporter(store=store, emit=emit, pinned=pinned).record(
            EVENT_DEVICE_WATCH_UNAVAILABLE, None, reason=reason)
    console(WATCH_UNAVAILABLE_CONSOLE.format(reason=reason))
    emit(device_state_line({
        "side": WIRE_SIDE[side], "device": None,
        "mode": MODE_PINNED if side in pinned else MODE_SYSTEM,
        "status": STATUS_UNAVAILABLE, "reason": None, "switched": False,
    }))


def open_follower(*, enabled: bool, open_system: Callable[[], SystemAudio], store,
                  emit: Callable[[str], None], console: Callable[[str], None],
                  side: str, pinned: AbstractSet[str], pa_ref: PaRef,
                  construct: Callable[[], Any], pyaudio_module: Any,
                  mic_is_on: Callable[[], bool],
                  restart_side: Callable[[str, DeviceInfo], None]) -> Optional[DeviceFollower]:
    """The follower, or None for today's path (`APP_FOLLOW_DEVICES=0`, or no
    Windows Core Audio here -- the second is reported)."""
    if not enabled:
        return None
    try:
        system = open_system()
    except SystemAudioUnavailable as exc:
        report_watch_unavailable(reason=type(exc).__name__, store=store, emit=emit,
                                 console=console, side=side, pinned=pinned)
        return None
    return DeviceFollower(
        system=system, store=store, emit=emit, pinned=pinned, pa_ref=pa_ref,
        construct=construct, mic_is_on=mic_is_on, pyaudio_module=pyaudio_module,
        restart_side=restart_side)


def start_follower(follower: DeviceFollower, *, store, emit: Callable[[str], None],
                   console: Callable[[str], None], side: str,
                   pinned: AbstractSet[str]) -> bool:
    """False when the device watch could not register: the caller drops the
    follower and runs today's path. `start()` has recorded the event; this
    adds the console line and the `[device-state]` line."""
    try:
        follower.start()
    except SystemAudioUnavailable as exc:
        report_watch_unavailable(reason=type(exc).__name__, store=store, emit=emit,
                                 console=console, side=side, pinned=pinned, record=False)
        return False
    return True


def supervisor_device_resolver(resolver: Callable[[Any], DeviceInfo], pa_ref: PaRef,
                               follower: Optional[DeviceFollower],
                               ) -> Optional[Callable[[], DeviceInfo]]:
    """None with the follower running: two watchers re-opening one capture
    would fight, and the supervisor's would re-open on a PortAudio a reload
    is terminating."""
    if follower is not None:
        return None
    return lambda: resolver(pa_ref.pa)


def keepalive_render_device(pyaudio_module: Any, pa: Any, *,
                            follower: Optional[DeviceFollower],
                            call_device: DeviceInfo,
                            warn: Callable[[str], None]) -> DeviceInfo:
    """Where the keep-alive renders. Without the follower, today's PortAudio
    default; with it, the output the call side records (its loopback's name),
    which the follower then moves it with. If that output cannot be found by
    name, the default rather than no keep-alive at all, and `warn` says why
    (the next call-side switch moves it onto the call's output)."""
    if follower is None:
        return resolve_default_render_device(pa)
    try:
        return resolve_render_device_by_name(pyaudio_module, pa, display_name(call_device))
    except DeviceOpenError as exc:
        warn(f"keep-alive is on the default output, not the call's: {exc}")
        return resolve_default_render_device(pa)


def restart_call_side(pair: Any, device: DeviceInfo) -> None:
    """The follower restarting a dead call side (ruling R10). It runs with the
    follower's `switch_lock` held.

    The follower may see the death before the supervisor's next poll does;
    one poll of the STOPPED supervisor writes its `dead` event first (a no-op
    if it already has), so stopping it here never swallows the report. On
    success the supervisor is started again, re-armed for a second death; a
    failed open raises and leaves it stopped, the death already recorded."""
    pair.supervisor.stop()
    if pair.capture.is_dead:
        pair.supervisor.poll_once()
    pair.capture.stop()
    pair.capture.start(device)
    pair.supervisor.start()
