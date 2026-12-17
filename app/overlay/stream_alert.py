"""When to raise a tray notification about the transcript, headless.

The overlay's status line says "transcription stopped", but a line is easy to
miss -- and was, in a window that had drifted off screen (2026-12-17). Losing
the transcript mid-call is the one failure worth interrupting for, so it gets a
Windows notification once when it happens, and once when it is back.

Only the fact, never call content: the texts below are fixed strings.
"""

from __future__ import annotations

from typing import Optional

from app.overlay.model import STATE_RECORDING, OverlayState
from app.web.status import REASON_STREAM_FAILURE, STATUS_FAILED

ALERT_TITLE = "Product Discovery Agent"
# Also raised for a dead capture device (the same status reason), so the text
# says what is true of both: stopped, and the app is trying to get it back.
STREAM_LOST_TEXT = "Transcription stopped. Trying to get it back..."
STREAM_BACK_TEXT = "Transcription is back"


def stream_is_lost(state: OverlayState) -> bool:
    """A recording whose capture/STT stream has failed (not the coach)."""
    return (state.phase == STATE_RECORDING and state.status == STATUS_FAILED
            and state.status_reason == REASON_STREAM_FAILURE)


def stream_alert(was_lost: bool, state: OverlayState) -> "tuple[bool, Optional[str]]":
    """(lost now, text to notify or None). Lost fires once on the change; back
    fires once when a still-running recording's stream is no longer failed.
    Outside a recording (stopping, ended) nothing fires and the flag resets,
    so the next call starts clean."""
    if state.phase != STATE_RECORDING:
        return False, None
    lost = stream_is_lost(state)
    if lost and not was_lost:
        return True, STREAM_LOST_TEXT
    if was_lost and not lost:
        return False, STREAM_BACK_TEXT
    return lost, None
