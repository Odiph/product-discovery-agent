"""What the loading banner shows at time `t`, and when it may close.

Pure arithmetic on `t` (seconds since the banner appeared): no clock, no Tk.
`splash.py` asks it every frame and draws the answer, so every timing rule
here is provable without waiting for it.

The pace was approved by the user on 2026-12-06 from a live mockup: a new
phrase about every 1.8s, typed out, on screen about 4s. Skipping and timing out
both wait for `ready`, the overlay being built behind the banner: the bar
never claims "done" for an app that is not, which is the spec's anti-goal.
"""

from __future__ import annotations

import random
from dataclasses import dataclass

MIN_SHOW_S = 4.0
PHRASE_S = 1.8
TYPE_S_PER_CHAR = 0.035
BAR_SEGMENTS = 18
ELLIPSIS = "..."

# Shown with ELLIPSIS appended. Inside jokes about interviewing well (the Mom
# Test: ask about the past, not opinions about the future; listen more than you
# talk). The user may edit this list freely.
PHRASES = (
    "HIDING THE PITCH DECK",
    "SHARPENING OPEN QUESTIONS",
    'UNLEARNING "WOULD YOU USE IT?"',
    "WARMING UP THE AWKWARD SILENCE",
    "MUTING THE INNER SALESPERSON",
    "BURYING THE FEATURE LIST",
    "ASKING WHY. ASKING WHY AGAIN",
    'TUNING EARS TO "THE LAST TIME"',
    "COUNTING TO FIVE BEFORE SPEAKING",
    "DUSTING OFF THE HYPOTHESES",
    "CALIBRATING THE NOD",
    "FORGETTING OUR OWN OPINIONS",
    "LOADING CURIOSITY",
    "PUTTING COMPLIMENTS IN THE BIN",
    "FOLLOWING THE MONEY",
    "PREPARING TO BE WRONG",
)

# Absorbs float error at exact boundaries (3.6 / 1.8 is 1.9999...).
_EPS = 1e-9


@dataclass(frozen=True)
class SplashModel:
    order: "tuple[str, ...]"

    @classmethod
    def shuffled(cls, rng: random.Random) -> "SplashModel":
        """A fresh order per launch, so no launch repeats a phrase before
        every phrase has been shown."""
        order = list(PHRASES)
        rng.shuffle(order)
        return cls(order=tuple(order))

    def phrase_at(self, t: float) -> str:
        index = int(t / PHRASE_S + _EPS) % len(self.order)
        return self.order[index] + ELLIPSIS

    def typed_at(self, t: float) -> str:
        """The part of the current phrase typed so far."""
        into_phrase = t - int(t / PHRASE_S + _EPS) * PHRASE_S
        chars = int(max(into_phrase, 0.0) / TYPE_S_PER_CHAR + _EPS)
        return self.phrase_at(t)[:chars]

    def bar_cells(self, t: float, *, ready: bool) -> int:
        cells = round(BAR_SEGMENTS * min(max(t, 0.0) / MIN_SHOW_S, 1.0))
        return cells if ready else min(cells, BAR_SEGMENTS - 1)

    def should_close(self, t: float, *, ready: bool, hovering: bool, skipped: bool) -> bool:
        """Never before the overlay is ready. A skip closes at once after
        that; otherwise the banner stays its full time, and longer while the
        pointer rests on a link, so the link is still there to click."""
        if not ready:
            return False
        if skipped:
            return True
        return t >= MIN_SHOW_S and not hovering
