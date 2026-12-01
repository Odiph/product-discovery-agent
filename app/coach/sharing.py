"""What the coach's models may see: only speech captured while the coach was ON.

Issue #28, re-audit I-1 (2026-11-30, the user: "make the promise true"). The
overlay and the guide promise that nothing said while the coach is OFF goes to
the AI model. The tracker already stopped hearing segments while off, but the
first generate cycle after the coach came back on sent the whole transcript so
far, off stretches included. This module decides, segment by segment, what may
be shared, for every call made at any point in the call (off -> on -> off ->
on: only the on stretches).

**The rule, on the wall clock both kinds of record carry (`written_at`).** An
off stretch runs from a `coach-off` event to the next `coach-on` event (or to
the end). Muted is not off: a muted coach runs, and is billed, as usual. A
segment's speech ended no later than its own `written_at`, and that is the end
used: `written_at - latency_s` is NOT, because a released microphone inflates
every later interviewer `latency_s` by the whole time it was released
(`app/session/mic_skew.py`), which would date speech said in an off stretch to
before it (post-impl audit 3, 2026-11-30). Where a segment BEGAN is not
recorded (`audio_start_s` is fabricated, and gate 35 forbids reading it), so
its span is taken from where the same speaker's previous segment ended
(`written_at - latency_s`, which that inflation only moves EARLIER, the safe
way), or the start of the session for their first. A segment is shared only if
that whole span lies outside every off stretch. Anything unreadable fails
closed: no readable `written_at`, or one earlier than a record written before
it (the wall clock was stepped back), withholds the segment; no readable
`latency_s` leaves the speaker's previous end where it was. So a segment that may have begun while
the coach was off is withheld too: never sharing a few seconds said after the
switch is the cost of never sharing anything said before it.

**State is replayed from the session record alone**, as coverage and skips
are, so a resumed session keeps its off stretches. A call that never went off
has no stretch, and every segment is shared unchanged: its prompts stay
byte-identical, and so does their cache.
"""

from __future__ import annotations

import math
import threading
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Iterable, Optional

from app.coach.mode_events import EVENT_COACH_OFF, EVENT_COACH_ON


@dataclass(frozen=True)
class TranscriptGap:
    """Where one or more segments were withheld. `app/coach/prompts.py`
    renders it as `TRANSCRIPT_GAP_NOTE`; it carries no text of its own."""

    kind: str = "gap"


def _get(record: Any, key: str) -> Any:
    if isinstance(record, dict):
        return record.get(key)
    return getattr(record, key, None)


def _latency(value: Any) -> Optional[float]:
    """A usable `latency_s`, or None: never a string, a bool, a NaN or a negative."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    value = float(value)
    return value if math.isfinite(value) and value >= 0.0 else None


def _wall_s(written_at: Any) -> Optional[float]:
    if not isinstance(written_at, str):
        return None
    try:
        return datetime.fromisoformat(written_at).timestamp()
    except ValueError:
        return None


class SharingFilter:
    """Fed every mode event and every segment in the order they were written;
    answers whether a segment may be shared. Thread-safe: the two capture
    streams and the control channel feed it from their own threads."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._stretches: "list[list[float]]" = []  # [start, end]; end inf while open
        self._last_end: "dict[str, float]" = {}
        self._verdicts: "dict[int, bool]" = {}
        self._latest_written = -math.inf  # records are written in order

    @classmethod
    def replayed(cls, records: "Iterable[Any]") -> "SharingFilter":
        sharing = cls()
        for record in records:
            kind = _get(record, "kind")
            if kind == "event":
                sharing.note_event(record)
            elif kind == "segment":
                sharing.note_segment(record)
        return sharing

    @property
    def ever_off(self) -> bool:
        with self._lock:
            return bool(self._stretches)

    def note_event(self, record: Any) -> None:
        """A `coach-off` opens a stretch, a `coach-on` (to on or to muted)
        closes it. Every other event is ignored."""
        event = _get(record, "event")
        if event not in (EVENT_COACH_OFF, EVENT_COACH_ON):
            return
        at = _wall_s(_get(record, "written_at"))
        with self._lock:
            if at is not None:
                self._latest_written = max(self._latest_written, at)
            open_stretch = bool(self._stretches) and math.isinf(self._stretches[-1][1])
            if event == EVENT_COACH_OFF and not open_stretch:
                # An unreadable time is read as "from the very start": never share less safely.
                self._stretches.append([at if at is not None else -math.inf, math.inf])
            elif event == EVENT_COACH_ON and open_stretch:
                self._stretches[-1][1] = at if at is not None else math.inf

    def note_segment(self, record: Any) -> bool:
        """Records and returns whether this segment may be shared. Must be
        called once per segment, in order, for both speakers."""
        speaker = _get(record, "speaker")
        written = _wall_s(_get(record, "written_at"))
        latency = _latency(_get(record, "latency_s"))
        with self._lock:
            start = self._last_end.get(speaker, -math.inf)
            # Its speech ended by the time it was written: that is its end.
            # Earlier than a record written before it, the clock was stepped
            # back, and the end is unknown.
            end = written if written is not None and written >= self._latest_written else None
            if written is not None:
                self._latest_written = max(self._latest_written, written)
                if latency is not None:
                    # Where the NEXT segment of this speaker may have begun.
                    self._last_end[speaker] = written - latency
            if not self._stretches:
                shared = True
            elif end is None:
                shared = False
            else:
                shared = all(end <= off_start or start >= off_end for off_start, off_end in self._stretches)
            seq = _get(record, "seq")
            if isinstance(seq, int):
                self._verdicts[seq] = shared
            return shared

    def shared(self, seq: int) -> "Optional[bool]":
        with self._lock:
            return self._verdicts.get(seq)


def shared_transcript(records: "Iterable[Any]") -> "tuple[list[Any], dict[int, bool]]":
    """(the segments to send, each withheld run replaced by one
    `TranscriptGap`; seq -> shared, for every segment). With no off stretch
    the list is exactly the segments read, in order."""
    records = list(records)
    sharing = SharingFilter.replayed(records)
    segments = [r for r in records if _get(r, "kind") == "segment"]
    verdicts = {_get(s, "seq"): bool(sharing.shared(_get(s, "seq"))) for s in segments}
    if not sharing.ever_off:
        return segments, verdicts
    out: "list[Any]" = []
    for segment in segments:
        if verdicts[_get(segment, "seq")]:
            out.append(segment)
        elif not out or not isinstance(out[-1], TranscriptGap):
            out.append(TranscriptGap())
    return out, verdicts
