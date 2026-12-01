"""What the device follower writes: session-record events and `[device-state]`
lines, kept apart from the decisions that produce them.

Records carry only the devices involved and exception TYPE names, never a
device list. A line is printed only when a side's content changes, plus one
per switch (`switched=true`).
"""

from __future__ import annotations

from typing import AbstractSet, Any, Callable, Optional

from app.capture.device_follow_sides import WIRE_SIDE, SideState
from app.capture.follow import REASON_CLASH_KEPT
from app.control import device_state_line

MODE_SYSTEM = "system"
MODE_PINNED = "pinned"
# Detail keys kept even when None: "no device" is itself the fact recorded.
_KEEP_NONE = ("device", "old_device")


class FollowReporter:
    def __init__(self, *, store, emit: Callable[[str], None], pinned: AbstractSet[str]) -> None:
        self._store = store
        self._emit = emit
        self._pinned = frozenset(pinned)

    def record(self, event: str, speaker: Optional[str], **detail: Any) -> None:
        payload: dict[str, Any] = {"side": WIRE_SIDE[speaker]} if speaker else {}
        payload.update({k: v for k, v in detail.items() if v is not None or k in _KEEP_NONE})
        self._store.append_event(event=event, speaker=speaker, detail=payload)

    def report(self, speaker: str, state: SideState, device: Optional[str], status: str, *,
               switched: bool) -> None:
        payload: dict[str, Any] = {
            "side": WIRE_SIDE[speaker], "device": device,
            "mode": MODE_PINNED if speaker in self._pinned else MODE_SYSTEM,
            "status": status, "reason": state.reason, "switched": switched,
        }
        if state.reason == REASON_CLASH_KEPT and state.clash_with:
            payload["clash_with"] = state.clash_with
        if state.failed:
            payload["failed"] = state.failed
        content = tuple(sorted((k, v) for k, v in payload.items() if k != "switched"))
        if not switched and content == state.reported:
            return
        state.reported = content
        self._emit(device_state_line(payload))
