"""Hold to start and hold to stop.

Starting or stopping a recording is the one click that must not happen by
accident. Ctrl+click guarded it, but nothing on screen said so. Holding the
button for about a second, while a bar fills, says it by itself: release
early and nothing happens.

Pure timing, so it is tested without Tk. The window presses with the time of
the press, polls `progress` to draw the bar, fires its action the first time
`complete` is true, and calls `released` on release, on the pointer leaving
the button and on focus loss.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Optional

HOLD_S = 1.0


@dataclass(frozen=True)
class Hold:
    started_at: Optional[float] = None

    def pressed(self, now: float) -> "Hold":
        return replace(self, started_at=now)

    def released(self) -> "Hold":
        return replace(self, started_at=None)

    def progress(self, now: float) -> float:
        if self.started_at is None:
            return 0.0
        return min(1.0, max(0.0, (now - self.started_at) / HOLD_S))

    def complete(self, now: float) -> bool:
        return self.progress(now) >= 1.0
