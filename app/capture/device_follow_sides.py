"""The device follower's per-side bookkeeping and its PortAudio mapping, kept
apart from the thread that drives them (`app/capture/device_follower.py`).

Mapping a Windows endpoint to a PortAudio device is by exact friendly name
within the side's flow: a capture endpoint is the non-loopback input of that
name, a render endpoint is the loopback named `<name> [Loopback]`. One match is
the device; none means PortAudio has not seen it (a reload may); two or more
is ambiguous and never guessed.

`SideState` is deliberately mutable: it is the follower thread's own running
memory for one side (switch time, the "heard" latch, the warning edge), owned
by that thread and rebuilt from scratch on a switch, never shared as a value.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from typing import Any, Optional

from app.capture.devices import (
    DeviceInfo,
    DeviceOpenError,
    display_name,
    list_capture_devices,
)
from app.capture.follow import TargetTracker
from app.capture.input_health import (
    SPEAKER_INTERVIEWEE,
    SPEAKER_INTERVIEWER,
    STATUS_MUTED,
    STATUS_NO_SIGNAL,
    STATUS_STALLED,
    SideReading,
)
from app.capture.levels import SILENCE_MAX_DBFS
from app.capture.system_audio import Endpoint, SystemSnapshot

LOOPBACK_SUFFIX = " [Loopback]"
LOUDEST_WINDOW_S = 10.0

# Call-side faults that need Windows' witness to be judged; once raised they
# are held through the interviewee's pauses (`hold_call_fault`).
CALL_FAULTS = frozenset({STATUS_STALLED, STATUS_NO_SIGNAL})

WIRE_SIDE = {SPEAKER_INTERVIEWER: "mic", SPEAKER_INTERVIEWEE: "call"}
_FLOW = {SPEAKER_INTERVIEWER: "capture", SPEAKER_INTERVIEWEE: "render"}


@dataclass
class SideState:
    tracker: TargetTracker
    switch_s: Optional[float] = None       # last switch / re-open / "mic on"; None until first seen
    heard: bool = False
    loud: deque = field(default_factory=deque)   # (now_s, peak dBFS) of the mic since the switch
    stall_reopened: bool = False
    status: Optional[str] = None           # last judged
    warning: Optional[str] = None          # the warning currently in force (edge state)
    reason: Optional[str] = None           # the last switch's reason, or why a switch failed
    clash_with: Optional[str] = None
    clash_noted: Optional[str] = None      # the clash already reported for the device we are on
    failed: Optional[str] = None           # the device a switch could not reach
    blocked: Optional[tuple] = None        # (endpoint id, devices_key) already tried and failed
    reported: Optional[tuple] = None       # the last [device-state] content, to report changes only
    mic_off: bool = False
    witness_since: Optional[float] = None  # call side: since when Windows' meter has shown sound
    witness_last_s: float = 0.0            # the last tick the meter showed sound
    witness_peak: Optional[float] = None   # that tick's peak
    dead_reported: bool = False
    restart_tried: Optional[tuple] = None  # (endpoint id, devices_key) a dead side was restarted on
    fault: Optional[str] = None            # call side: the fault held up (`hold_call_fault`)
    fault_since: Optional[float] = None    # when it was first judged
    off_device: Optional[DeviceInfo] = None  # mic: the device it had when the operator turned it off
    reopened: bool = False                 # a fresh open since the warning in force was raised
    opens: Optional[int] = None            # the capture's open_count the follower last accounted for
    opened_device: Optional[DeviceInfo] = None  # the device of that open

    def restart(self, now_s: float, *, keep_stall: bool = False) -> None:
        """A new stream (switch, re-open, "mic on"): it must prove itself again."""
        self.switch_s = now_s
        self.reopened = True
        self.heard = False
        self.loud.clear()
        self.witness_since = None
        self.fault = self.fault_since = None
        if not keep_stall:
            self.stall_reopened = False


def devices_key(snap: SystemSnapshot) -> frozenset:
    """The device part of a snapshot, order-free. Sessions are left out on
    purpose: they come and go every few seconds with any app's sound, and a
    failed switch is retried only when a DEVICE changes, never in a loop behind
    a browser tab."""
    return frozenset(snap.endpoints) | frozenset({
        ("default-comms-capture", snap.default_comms_capture),
        ("default-console-capture", snap.default_console_capture),
        ("default-console-render", snap.default_console_render),
    })


def endpoint_ids_for(snap: SystemSnapshot, speaker: str, device: DeviceInfo) -> tuple[str, ...]:
    """Every endpoint (snapshot order) that `device` could be, by name and flow."""
    name = display_name(device)
    return tuple(e.id for e in snap.endpoints if e.flow == _FLOW[speaker] and e.name == name)


def portaudio_matches(pyaudio_module, pa, endpoint: Endpoint) -> list[DeviceInfo]:
    if endpoint.flow == "render":
        wanted, loopback = endpoint.name + LOOPBACK_SUFFIX, True
    else:
        wanted, loopback = endpoint.name, False
    return [d for d in list_capture_devices(pyaudio_module, pa)
            if d.is_loopback == loopback and d.name == wanted]


def same_device(pyaudio_module, pa, device: DeviceInfo) -> DeviceInfo:
    """`device` as a NEW PortAudio lists it (indices may have moved)."""
    found = [d for d in list_capture_devices(pyaudio_module, pa)
             if d.is_loopback == device.is_loopback and d.name == device.name]
    if len(found) != 1:
        raise DeviceOpenError(
            f"'{device.name}' is {'not listed' if not found else 'listed more than once'} "
            "after the PortAudio reload.")
    return found[0]


def hold_call_fault(state: SideState, health: Any, status: str, now_s: float) -> str:
    """The call side's status with a fault held up (R14, "keep the warning up
    until it is good").

    The judge is memoryless and may only fault the call side while Windows'
    meter witnesses sound, so in each of the interviewee's pauses a dead
    loopback would read "listening" again and its warning would clear, only
    to come back 3 s into the next sentence. Once a fault (stalled /
    no-signal) is judged it is therefore kept until the loopback delivers
    non-zero audio after the fault began; a mute passes through and the fault
    returns after it. A switch or re-open resets it (`SideState.restart`)."""
    if status in CALL_FAULTS:
        if state.fault_since is None:
            state.fault_since = now_s
        state.fault = status
        return status
    if state.fault_since is None:
        return status
    last = health.last_nonzero_audio_monotonic
    if last is not None and last > state.fault_since:
        state.fault = state.fault_since = None  # real audio since: it is good again
        return status
    return status if status == STATUS_MUTED else state.fault


def _since(last: Optional[float], switch_s: float, now_s: float) -> Optional[float]:
    if last is None or last < switch_s:
        return None
    return max(0.0, now_s - last)


def build_reading(state: SideState, speaker: str, capture: Any, now_s: float, *,
                  windows_peak: Optional[float], muted: Optional[bool],
                  hands_free: bool, witnessed_s: Optional[float] = None) -> SideReading:
    """The judge's input, updating the side's "heard" latch and 10 s loudness
    as it goes. Audio from before the switch never counts: a peak is only
    believed once the new stream has delivered a non-zero buffer.

    `witnessed_s` (call side): how long Windows' meter has CONTINUOUSLY shown
    sound. The loopback's ages are clamped to it, so a call-side fault needs
    3 s of witnessed sound with no audio, not a meter that rose a moment
    before the loopback's next buffer after a long quiet stretch."""
    health = capture.health
    switch_s = state.switch_s if state.switch_s is not None else now_s
    since_real = _since(health.last_real_audio_monotonic, switch_s, now_s)
    since_nonzero = _since(health.last_nonzero_audio_monotonic, switch_s, now_s)
    peak = capture.recent_peak_dbfs(at_s=now_s)
    loudest: Optional[float] = None
    if speaker == SPEAKER_INTERVIEWER:
        if since_nonzero is not None and peak is not None:
            state.loud.append((now_s, peak))
            if peak > SILENCE_MAX_DBFS:
                state.heard = True
        while state.loud and state.loud[0][0] < now_s - LOUDEST_WINDOW_S:
            state.loud.popleft()
        loudest = max((p for _, p in state.loud), default=None)
    else:
        if since_nonzero is not None:
            state.heard = True
        if witnessed_s is not None:
            since_real = witnessed_s if since_real is None else min(since_real, witnessed_s)
            since_nonzero = witnessed_s if since_nonzero is None else min(since_nonzero, witnessed_s)
    return SideReading(
        side=speaker, now_s=now_s, since_switch_s=max(0.0, now_s - switch_s),
        since_real_buffer_s=since_real, since_nonzero_s=since_nonzero,
        recent_peak_dbfs=peak, windows_peak=windows_peak, muted=muted,
        hands_free=hands_free, heard_since_switch=state.heard, loudest_10s_dbfs=loudest)
