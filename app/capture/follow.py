"""Which endpoint each capture side should be on, and when a change is real.

Pure decisions: no I/O, no COM, no threads. The follower feeds in a
SystemSnapshot and gets back a Target per side; the TargetTracker then
holds a change back until it has stayed put.

Why these rules exist:
- The call app's own audio session is the truest sign of where the call is
  happening, so it beats the Windows default.
- 2026-08-15 Bose clash: a Bluetooth headset's hands-free (HFP) microphone
  drops its stereo playback to telephone quality and can silence the
  recording. If the call's output is that headset in stereo, the mic must not
  be that headset's hands-free endpoint.
- Connecting a headset makes Windows flip defaults several times in a burst;
  switching on each flip would restart capture over and over, hence debounce.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping, Optional

from app.capture.system_audio import Endpoint, SystemSnapshot

CALL_APPS: frozenset[str] = frozenset({
    "zoom.exe", "ms-teams.exe", "teams.exe", "webex.exe", "ciscocollabhost.exe",
    "slack.exe", "discord.exe", "chrome.exe", "msedge.exe", "firefox.exe",
    "brave.exe", "opera.exe",
})

REASON_WINDOWS_DEFAULT = "windows-default"
REASON_CALL_MOVED = "call-moved"
REASON_DEVICE_REMOVED = "device-removed"
REASON_CLASH_KEPT = "clash-kept"
REASON_STALLED = "stalled"
REASON_RELOAD = "reload"
REASON_AMBIGUOUS = "ambiguous"


@dataclass(frozen=True)
class Target:
    endpoint_id: Optional[str]   # None: nothing suitable
    reason: str
    clash_with: Optional[str] = None   # the call-side render endpoint's name when the clash rule decided


def _has_call_app(snap: SystemSnapshot, endpoint_id: str) -> bool:
    return bool(snap.sessions.get(endpoint_id, frozenset()) & CALL_APPS)


def call_target(snap: SystemSnapshot, *, last_sound: Mapping[str, float]) -> Target:
    """The render endpoint the call is playing on; the Windows default if none.

    Several call outputs (a browser plus Teams): the one that last made sound
    wins, so a silent leftover session never steals the follow. Ties go to the
    first in snapshot order.
    """
    candidates = [e for e in snap.endpoints if e.flow == "render" and _has_call_app(snap, e.id)]
    if candidates:
        best = max(candidates, key=lambda e: last_sound.get(e.id, float("-inf")))
        return Target(best.id, REASON_CALL_MOVED)
    return Target(snap.default_console_render, REASON_WINDOWS_DEFAULT)


def _clashes(mic: Endpoint, render: Optional[Endpoint]) -> bool:
    """A hands-free mic on the same headset as a stereo (not hands-free) output.

    A missing container id never matches: None == None is not "same headset".
    """
    return (
        render is not None
        and mic.hands_free
        and not render.hands_free
        and mic.container_id is not None
        and mic.container_id == render.container_id
    )


def mic_target(snap: SystemSnapshot, *, call_endpoint_id: Optional[str]) -> Target:
    """The capture endpoint for the interviewer's mic.

    A call app's own capture session wins (even hands-free: the call already
    chose it). Otherwise the Windows communications default, unless that is the
    hands-free side of the call's stereo headset (the 2026-08-15 clash); then
    fall through the console default and the first non-hands-free capture.
    """
    for e in snap.endpoints:
        if e.flow == "capture" and _has_call_app(snap, e.id):
            return Target(e.id, REASON_CALL_MOVED)

    default = snap.endpoint(snap.default_comms_capture) if snap.default_comms_capture else None
    if default is None:
        return Target(None, REASON_WINDOWS_DEFAULT)
    render = snap.endpoint(call_endpoint_id) if call_endpoint_id else None
    if render is not None and render.flow != "render":
        render = None
    if not _clashes(default, render):
        return Target(default.id, REASON_WINDOWS_DEFAULT)

    console = snap.endpoint(snap.default_console_capture) if snap.default_console_capture else None
    if console is not None and not console.hands_free:
        return Target(console.id, REASON_CLASH_KEPT, clash_with=render.name)
    for e in snap.endpoints:
        if e.flow == "capture" and not e.hands_free and e.id != default.id:
            return Target(e.id, REASON_CLASH_KEPT, clash_with=render.name)
    return Target(None, REASON_CLASH_KEPT, clash_with=render.name)


class TargetTracker:
    """Commits a new target only after it has held for `debounce_s`.

    Targets compare by endpoint id; a changed reason alone is not a switch.
    The first target ever offered commits at once: the session's starting
    device must not wait. After that, a different endpoint must be offered
    continuously (timed from its first offer, reset by any other endpoint in
    between) so a headset-connect burst yields one switch, not several.
    """

    def __init__(self, *, debounce_s: float = 1.5) -> None:
        self._debounce_s = debounce_s
        self._committed: Optional[Target] = None
        self._has_committed = False
        self._pending: Optional[Target] = None
        self._pending_since = 0.0

    @property
    def committed(self) -> Optional[Target]:
        return self._committed

    def offer(self, target: Target, *, now_s: float) -> Optional[Target]:
        """The target to switch to NOW, or None."""
        if not self._has_committed:
            self._has_committed = True
            self._committed = target
            return target
        if target.endpoint_id == self._committed.endpoint_id:
            self._pending = None
            return None
        if self._pending is None or self._pending.endpoint_id != target.endpoint_id:
            self._pending = target
            self._pending_since = now_s
        else:
            self._pending = target
        if now_s - self._pending_since >= self._debounce_s:
            self._committed = target
            self._pending = None
            return target
        return None
