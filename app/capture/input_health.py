"""Is this capture side actually hearing? A pure judge over one side's readings.

Why it exists: 2026-08-17 a side delivered buffers of exact zeros for a whole
interview and nothing said so, because every buffer counted as "real audio".
Why it is careful: the 2026-08-18 feed_watch lesson is that the interviewer is
SUPPOSED to be silent for minutes, so silence by itself is never a warning.
Only structural facts are: a mute, no buffers at all, or buffers of exact zeros.

The call side needs a witness before zeros or missing buffers count. The
keep-alive renders zeros on purpose, and a silent WASAPI loopback delivers no
buffers, so both are normal until Windows' own meter (`windows_peak`) says
something is playing. The judge is memoryless: the follower computes the
"since the switch" figures and the `heard_since_switch` / `loudest_10s_dbfs`
summaries, so a pause after being heard never falls back to "listening".
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from app.capture.levels import SILENCE_MAX_DBFS, TOO_QUIET_MAX_DBFS

STATUS_LISTENING = "listening"
STATUS_HEARING = "hearing"
STATUS_STALLED = "stalled"
STATUS_NO_SIGNAL = "no-signal"
STATUS_MUTED = "muted"
STATUS_QUIET = "quiet"
STATUS_NARROWBAND = "narrowband"
STATUS_UNAVAILABLE = "unavailable"
# Reported by the device follower, never by `judge`: the side's capture died.
STATUS_DEAD = "dead"

STALL_S = 3.0
WITNESS_PEAK = 0.01  # Windows' meter above this means the endpoint is playing

# The interviewer is the microphone; the interviewee is the call (loopback) side.
SPEAKER_INTERVIEWER = "interviewer"
SPEAKER_INTERVIEWEE = "interviewee"


@dataclass(frozen=True)
class SideReading:
    side: str                              # "interviewer" | "interviewee"
    now_s: float
    since_switch_s: float
    since_real_buffer_s: Optional[float]   # None: no buffer since the switch
    since_nonzero_s: Optional[float]       # None: no non-zero sample since the switch
    recent_peak_dbfs: Optional[float]      # CaptureStream.recent_peak_dbfs()
    windows_peak: Optional[float]          # SystemAudio.peak() of this side's endpoint
    muted: Optional[bool]
    hands_free: bool
    heard_since_switch: bool
    loudest_10s_dbfs: Optional[float]


def _stale(age_s: Optional[float], since_switch_s: float) -> bool:
    """Nothing for STALL_S: either the last one is old, or none since the switch."""
    if age_s is None:
        return since_switch_s >= STALL_S
    return age_s >= STALL_S


def judge(reading: SideReading) -> str:
    r = reading
    if r.muted:
        return STATUS_MUTED
    is_mic = r.side == SPEAKER_INTERVIEWER
    # The call side may only warn when Windows itself hears sound.
    may_warn = is_mic or (r.windows_peak is not None and r.windows_peak > WITNESS_PEAK)
    if may_warn:
        if _stale(r.since_real_buffer_s, r.since_switch_s):
            return STATUS_STALLED
        if _stale(r.since_nonzero_s, r.since_switch_s):
            return STATUS_NO_SIGNAL
    if not r.heard_since_switch:
        return STATUS_LISTENING
    if is_mic:
        if r.hands_free:
            return STATUS_NARROWBAND
        if (
            r.loudest_10s_dbfs is not None
            and SILENCE_MAX_DBFS < r.loudest_10s_dbfs <= TOO_QUIET_MAX_DBFS
        ):
            return STATUS_QUIET
    return STATUS_HEARING
