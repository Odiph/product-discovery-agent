"""Marked moments (UX redesign phase 2): the operator pressed "Mark this
moment" during a call. One JSON line per mark, `{"t": <seconds>, ...}`, in
the session folder's `marks.jsonl` -- never in `transcript.jsonl`, whose
readers (render's ordering, the evidence seq remap) broke the last time an
extra record type was added there.

`t` is on the session store's own clock (the one events carry as `at_s`),
so a mark sorts among segments by session time exactly like an event.
"""
from __future__ import annotations

import json
from pathlib import Path

MARKS_FILENAME = "marks.jsonl"


def read_marks(session_dir: Path) -> "tuple[float, ...]":
    """Every mark's time, ascending. Tolerant: a missing file is no marks, and
    a torn or malformed line (a crash mid-write) is skipped, never raised."""
    try:
        text = (Path(session_dir) / MARKS_FILENAME).read_text(encoding="utf-8")
    except OSError:
        return ()
    times: "list[float]" = []
    for line in text.splitlines():
        try:
            record = json.loads(line)
        except ValueError:
            continue
        value = record.get("t") if isinstance(record, dict) else None
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            continue
        times.append(float(value))
    return tuple(sorted(times))
