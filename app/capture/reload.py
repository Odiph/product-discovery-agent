"""Reloading PortAudio so a device plugged in after the recording began can be
opened. PortAudio reads its device list once per PyAudio instance, so the only
way to see a new device is a new instance: suspend both capture streams (they
keep emitting synthesized frames on the same clock, so downstream audio time
does not jump), stop the keep-alive, terminate, construct, resume, move the
keep-alive. A hardware spike measured a ~40-50 ms gap and showed this safe on
the main and on a worker thread.

`construct` is passed in (`app.main.construct_pyaudio`) because that function
is the one PyAudio construction site (S13). This module spawns no threads of its own (the keep-alive's
`move` restarts the keep-alive's thread); the caller picks which thread runs it.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Any, Callable, Mapping, Optional

from app.capture.devices import DeviceInfo
from app.capture.keepalive import KeepAliveStream
from app.capture.stream import CaptureStream

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ReloadResult:
    pa: Any
    opened: Mapping[str, DeviceInfo]  # side -> device re-opened
    failed: Mapping[str, str]  # side -> exception type name
    gap_ms: int


def reload_portaudio(
    *,
    pa,
    construct: Callable[[], Any],
    captures: Mapping[str, CaptureStream],
    targets: Mapping[str, Callable[[Any], DeviceInfo]],
    keepalive: Optional[KeepAliveStream],
    keepalive_target: Optional[Callable[[Any], DeviceInfo]],
) -> ReloadResult:
    """A side whose target lookup or resume fails is marked dead (the
    supervisor reports it) and recorded in `failed`; the other side still
    resumes. Only a failing `construct()` propagates -- with no PortAudio
    nothing else can be done, so every running capture is marked dead first."""
    started = time.monotonic()
    running = {side: c for side, c in captures.items() if c.is_running}
    for capture in running.values():
        capture.suspend()
    if keepalive is not None:
        keepalive.stop()
    try:
        pa.terminate()
    except Exception as exc:  # noqa: BLE001 -- a failed terminate must not stop the rebuild
        logger.warning("portaudio terminate failed error_type=%s", type(exc).__name__)
    try:
        new_pa = construct()
    except Exception as exc:
        logger.error("portaudio construct failed error_type=%s", type(exc).__name__)
        for capture in running.values():
            capture.mark_dead()
        raise

    opened: dict[str, DeviceInfo] = {}
    failed: dict[str, str] = {}
    for side, capture in captures.items():
        if side not in running:
            capture.adopt_pa(new_pa)
            continue
        try:
            device = targets[side](new_pa)
            capture.resume(new_pa, device)
            if capture.is_dead:
                raise RuntimeError("capture died during the reload")
        except Exception as exc:  # noqa: BLE001 -- one side failing must not stop the other
            failed[side] = type(exc).__name__
            capture.mark_dead()
            # The operator's next "mic on" must open on the live PortAudio,
            # not the terminated one this side was holding.
            capture.adopt_pa(new_pa)
            logger.warning(
                "portaudio reload could not resume side=%s error_type=%s",
                side, failed[side],
            )
        else:
            opened[side] = device
    gap_ms = int((time.monotonic() - started) * 1000)

    if keepalive is not None and keepalive_target is not None:
        try:
            keepalive.move(new_pa, keepalive_target(new_pa))
        except Exception as exc:  # noqa: BLE001 -- keep-alive is best-effort
            keepalive.opened = False
            keepalive.warning = f"keep-alive could not move after reload: {type(exc).__name__}"
            logger.warning("keep-alive move failed error_type=%s", type(exc).__name__)
    return ReloadResult(pa=new_pa, opened=opened, failed=failed, gap_ms=gap_ms)
