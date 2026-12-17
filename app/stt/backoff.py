"""Reconnect backoff: `min(cap, base * 2^(attempt-1))` with +-20% jitter.

The same shape the browser page already uses for its own wire (config
`RECONNECT_BACKOFF_*`, 03-RESEARCH §2), now available to Python: the live
transcription worker reopens a dead engine session with it (2026-12-17).
"""

from __future__ import annotations

import random
from typing import Protocol

JITTER = 0.2


class _Uniform(Protocol):
    def uniform(self, low: float, high: float) -> float: ...


def backoff_delay_s(attempt: int, *, base_ms: int, cap_ms: int, rng: "_Uniform" = random) -> float:
    """Seconds to wait before reconnect `attempt` (1 for the first retry)."""
    exponent = max(0, attempt - 1)
    # Capped before the power can grow without bound on a long outage.
    raw_ms = min(cap_ms, base_ms * (2 ** min(exponent, 32)))
    return raw_ms * rng.uniform(1 - JITTER, 1 + JITTER) / 1000.0
