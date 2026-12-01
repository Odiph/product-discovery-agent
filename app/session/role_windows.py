"""What the `confirm-speakers` preview shows so the operator can spot, by eye,
a stretch of an imported recording where the speaker labels are swapped.

A file pass's labels can flip for whole stretches, and the preview's few
longest turns per role cannot show that. So the preview also samples the
whole recording: for every 3-minute window, the longest turn each side said
in it, plus how often the role changes. Nothing here judges a window -- an
earlier heuristic that tried (who asks the questions, who talks most) missed
most of a fully inverted opening on a real interview and flagged stretches
that were right, so the reading is left to the operator.

A turn belongs to the window its `audio_end_s` falls in. A window nobody
spoke in is left out; a side that said nothing in a window has no turn there.
Local and read-only: no audio, no model, no vendor.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable

WINDOW_S = 180.0

ROLES = ("interviewer", "interviewee")


@dataclass(frozen=True)
class Window:
    start_s: float
    end_s: float
    # role -> that side's longest turn in the window; a side that said
    # nothing in it is absent.
    turns: "dict[str, dict[str, Any]]"


def _end(turn: "dict[str, Any]") -> float:
    value = turn.get("audio_end_s")
    return float(value) if isinstance(value, (int, float)) else 0.0


def _length(turn: "dict[str, Any]") -> int:
    return len(str(turn.get("text") or ""))


def _labelled(turns: "Iterable[dict[str, Any]]") -> "list[dict[str, Any]]":
    return sorted((t for t in turns if t.get("speaker") in ROLES), key=_end)


def sample_windows(turns: "Iterable[dict[str, Any]]", *, window_s: float = WINDOW_S) -> "list[Window]":
    """The windows holding at least one turn, in time order. Ties for the
    longest turn go to the earlier one."""
    longest: "dict[int, dict[str, dict[str, Any]]]" = {}
    for turn in _labelled(turns):
        index = int(_end(turn) // window_s)
        sides = longest.get(index, {})
        current = sides.get(turn["speaker"])
        if current is None or _length(turn) > _length(current):
            longest[index] = {**sides, turn["speaker"]: turn}
    return [
        Window(start_s=i * window_s, end_s=(i + 1) * window_s, turns=sides)
        for i, sides in sorted(longest.items())
    ]


def role_changes(turns: "Iterable[dict[str, Any]]") -> "tuple[int, float]":
    """(how many times the role changes from one turn to the next, in time
    order; the recording's length in minutes, to its last turn's end)."""
    ordered = _labelled(turns)
    changes = sum(1 for a, b in zip(ordered, ordered[1:]) if a["speaker"] != b["speaker"])
    return changes, (_end(ordered[-1]) / 60.0 if ordered else 0.0)
