"""The keep-alive follows the call side (spec: it exists so the recorded
output keeps delivering packets, so it moves with every call-side switch).

It stays best-effort, as `keepalive.py` intends, but never silent: a move that
fails, or a stream that did not open after a move or a reload, is recorded
(the render device's name and the exception TYPE) and left on the keep-alive's
`warning` for the status line.
"""

from __future__ import annotations

import logging
from typing import Any, Optional

from app.capture.device_follow_report import FollowReporter
from app.capture.devices import resolve_render_device_by_name
from app.capture.input_health import SPEAKER_INTERVIEWEE

logger = logging.getLogger(__name__)

EVENT_KEEPALIVE_MOVE_FAILED = "keepalive-move-failed"  # detail: side, device (render), reason
_OPEN_FAILED = "open-failed"


def move_keepalive(keepalive: Optional[Any], *, pyaudio_module: Any, pa: Any,
                   render_name: str, out: FollowReporter) -> None:
    """After an ordinary call-side re-open: render on the call's new output."""
    if keepalive is None:
        return
    try:
        keepalive.move(pa, resolve_render_device_by_name(pyaudio_module, pa, render_name))
    except Exception as exc:  # noqa: BLE001 -- keep-alive is best-effort, but never silent
        reason = type(exc).__name__
        _failed(keepalive, render_name, reason, out)
        keepalive.warning = f"keep-alive could not follow the call side: {reason}"
        return
    if getattr(keepalive, "opened", True) is False:
        _failed(keepalive, render_name, _OPEN_FAILED, out)  # its own warning says why


def check_keepalive(keepalive: Optional[Any], *, render_name: str, out: FollowReporter) -> None:
    """After a PortAudio reload, which moves the keep-alive itself."""
    if keepalive is not None and getattr(keepalive, "opened", True) is False:
        _failed(keepalive, render_name, _OPEN_FAILED, out)


def _failed(keepalive: Any, render_name: str, reason: str, out: FollowReporter) -> None:
    logger.warning("keep-alive could not follow the call side error_type=%s", reason)
    out.record(EVENT_KEEPALIVE_MOVE_FAILED, SPEAKER_INTERVIEWEE, device=render_name, reason=reason)
