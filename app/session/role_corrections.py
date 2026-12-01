"""The operator's corrections to who said what in an imported recording, kept
in `role_corrections.json` in the session directory until (and after) the
speakers are confirmed.

A file pass's speaker labels can flip for whole stretches, so one global swap
is not always enough. Three kinds of correction are recorded here:

- `interviewer_label`: which raw engine speaker label is the interviewer, in
  place of "the first voice heard is the interviewer". Every other label, and
  a turn with no label, is then the interviewee.
- `swap_ranges`: stretches whose roles are exchanged, by time.
- `set_turns`: one turn's role, stated outright.

**Which turns a range takes.** A turn is in `from-to` when its END time, as
the preview shows it (`audio_end_s` cut to the whole second, `[mm:ss]`), is
from `from` to `to`, both ends included. So a turn that started before `from`
and ended inside the range is in it; one that started inside and ended after
`to` is not. Ranges that overlap flip a turn once, not twice.

**The order** in which a turn's role is worked out, every time, from the file
pass's own role (`pass_speaker`, which nothing rewrites -- so applying the
same corrections twice can never flip anything twice):

1. the base role: from `interviewer_label` if one is recorded, otherwise the
   file pass's role (`pass_speaker`);
2. a turn the voiceprint disputed is flipped if `--disputed voiceprint`;
3. a turn inside any swap range is flipped;
4. every turn is flipped if `--swap`;
5. a turn named in `set_turns` gets that role, whatever steps 1-4 said.

`--swap` and `--disputed` are given at confirmation; the rest is in the file,
so a re-run reads the same corrections and comes to the same roles. The
format is meant to be shared with any other surface that edits the roles.
Local and pure: no audio, no vendor, no model.
"""

from __future__ import annotations

import json
import math
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Optional, Sequence

CORRECTIONS_FILENAME = "role_corrections.json"
FORMAT_VERSION = 1

INTERVIEWER = "interviewer"
INTERVIEWEE = "interviewee"
ROLES = (INTERVIEWER, INTERVIEWEE)

_TIME = re.compile(r"(\d+):([0-5]\d)")
_SET_TURN = re.compile(r"\s*(\d+)\s*=\s*(\S+)\s*")


class CorrectionError(Exception):
    """A correction that cannot be parsed, does not fit the transcript, or a
    corrections file that cannot be read."""


@dataclass(frozen=True)
class Corrections:
    interviewer_label: Optional[str] = None
    # (from, to) in whole seconds, both included; sorted, no duplicates.
    swap_ranges: "tuple[tuple[int, int], ...]" = ()
    # (seq, role); sorted by seq, one entry per seq.
    set_turns: "tuple[tuple[int, str], ...]" = ()

    @property
    def is_empty(self) -> bool:
        return self.interviewer_label is None and not self.swap_ranges and not self.set_turns


EMPTY = Corrections()


# --- parsing ----------------------------------------------------------------------

def parse_time(text: str) -> int:
    """`mm:ss` (minutes may run past 59, e.g. `75:30`) to whole seconds."""
    match = _TIME.fullmatch(text.strip())
    if match is None:
        raise CorrectionError(f"{text!r} is not a time: write it as mm:ss, e.g. 11:05 (or 75:30 past the hour)")
    return int(match.group(1)) * 60 + int(match.group(2))


def parse_range(text: str) -> "tuple[int, int]":
    parts = text.split("-")
    if len(parts) != 2:
        raise CorrectionError(f"{text!r} is not a range: write it as mm:ss-mm:ss, e.g. 00:00-11:05")
    start, end = parse_time(parts[0]), parse_time(parts[1])
    if start > end:
        raise CorrectionError(f"the range {text!r} is out of order: its start comes after its end")
    return start, end


def parse_set_turn(text: str) -> "tuple[int, str]":
    match = _SET_TURN.fullmatch(text)
    if match is None or int(match.group(1)) < 1:
        raise CorrectionError(f"{text!r} is not a turn role: write it as <seq>=interviewer or <seq>=interviewee")
    role = match.group(2)
    if role not in ROLES:
        raise CorrectionError(f"{text!r}: the role must be interviewer or interviewee, not {role!r}")
    return int(match.group(1)), role


def mmss(seconds: float) -> str:
    """The `[mm:ss]` the preview prints, cut (not rounded) to the second."""
    minutes, secs = divmod(int(seconds), 60)
    return f"{minutes:02d}:{secs:02d}"


# --- checking and adding ----------------------------------------------------------

def add(
    current: Corrections,
    turns: "Sequence[dict[str, Any]]",
    *,
    interviewer_label: Optional[str] = None,
    swap_ranges: "Iterable[tuple[int, int]]" = (),
    set_turns: "Iterable[tuple[int, str]]" = (),
) -> Corrections:
    """`current` with these added, each checked against `turns` first. A new
    record: `current` is left as it was. A later role for a turn replaces the
    earlier one; a range already recorded is not recorded twice."""
    swap_ranges, set_turns = list(swap_ranges), list(set_turns)
    _check(turns, interviewer_label, swap_ranges, [seq for seq, _ in set_turns])
    return Corrections(
        interviewer_label=interviewer_label if interviewer_label is not None else current.interviewer_label,
        swap_ranges=tuple(sorted(set(current.swap_ranges) | set(swap_ranges))),
        set_turns=tuple(sorted({**dict(current.set_turns), **dict(set_turns)}.items())),
    )


def check(corrections: Corrections, turns: "Sequence[dict[str, Any]]") -> None:
    """Raises `CorrectionError` unless every recorded correction fits these
    turns. `add` checks what it is given; this checks a record read back from
    the file, which may have been written by hand or for another transcript."""
    _check(turns, corrections.interviewer_label, corrections.swap_ranges,
           [seq for seq, _ in corrections.set_turns])


def _check(turns: "Sequence[dict[str, Any]]", interviewer_label: Optional[str],
           swap_ranges: "Iterable[tuple[int, int]]", seqs: "Iterable[int]") -> None:
    if interviewer_label is not None:
        _check_label(interviewer_label, turns)
    for start, end in swap_ranges:
        _check_range(start, end, turns)
    known = {t.get("seq") for t in turns}
    for seq in seqs:
        if seq not in known:
            raise CorrectionError(f"there is no turn {seq} in this transcript (turns run {_seq_span(turns)})")


def _labels(turns: "Iterable[dict[str, Any]]") -> "list[str]":
    return sorted({str(t["speaker_label"]) for t in turns if t.get("speaker_label") is not None})


def _check_label(label: str, turns: "Sequence[dict[str, Any]]") -> None:
    known = _labels(turns)
    if label not in known:
        shown = ", ".join(repr(k) for k in known) or "none"
        raise CorrectionError(f"there is no engine label {label!r} in this transcript (its labels: {shown})")


def _check_range(start: int, end: int, turns: "Sequence[dict[str, Any]]") -> None:
    if not any(ends_within(t, start, end) for t in turns):
        last = max((e for e in map(_end, turns) if e is not None), default=0.0)
        raise CorrectionError(
            f"no turn ends between {mmss(start)} and {mmss(end)} (the last turn ends at {mmss(last)})"
        )


def _seq_span(turns: "Sequence[dict[str, Any]]") -> str:
    seqs = [t["seq"] for t in turns if isinstance(t.get("seq"), int)]
    return f"{min(seqs)}-{max(seqs)}" if seqs else "none"


# --- applying ---------------------------------------------------------------------

def _end(turn: "dict[str, Any]") -> Optional[float]:
    """The turn's end time, or None when it is not a finite, non-negative
    number (a damaged transcript): such a turn is in no range."""
    value = turn.get("audio_end_s")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    value = float(value)
    return value if math.isfinite(value) and value >= 0 else None


def ends_within(turn: "dict[str, Any]", start: int, end: int) -> bool:
    value = _end(turn)
    return value is not None and start <= int(value) <= end


def _other(role: str) -> str:
    return INTERVIEWEE if role == INTERVIEWER else INTERVIEWER


def _base_role(turn: "dict[str, Any]", interviewer_label: Optional[str]) -> str:
    if interviewer_label is not None:
        label = turn.get("speaker_label")
        return INTERVIEWER if label is not None and str(label) == interviewer_label else INTERVIEWEE
    return turn.get("pass_speaker", turn["speaker"])


def role_of(turn: "dict[str, Any]", corrections: Corrections, *, swap: bool = False,
            disputed_to_voiceprint: bool = False) -> str:
    """One turn's role, by the order in the module docstring."""
    role = _base_role(turn, corrections.interviewer_label)
    if disputed_to_voiceprint and turn.get("disputed"):
        role = _other(role)
    if any(ends_within(turn, start, end) for start, end in corrections.swap_ranges):
        role = _other(role)
    if swap:
        role = _other(role)
    return dict(corrections.set_turns).get(turn.get("seq"), role)


def apply(turns: "Iterable[dict[str, Any]]", corrections: Corrections, *, swap: bool = False,
          disputed_to_voiceprint: bool = False) -> "list[dict[str, Any]]":
    """New turns with `speaker` worked out afresh; the given ones are untouched."""
    return [
        {**t, "speaker": role_of(t, corrections, swap=swap, disputed_to_voiceprint=disputed_to_voiceprint)}
        for t in turns
    ]


def describe(corrections: Corrections, turns: "Sequence[dict[str, Any]]") -> "list[str]":
    """One line per recorded correction, for the operator to read back."""
    lines = []
    if corrections.interviewer_label is not None:
        lines.append(f"interviewer label: {corrections.interviewer_label!r} (instead of the first voice heard)")
    for start, end in corrections.swap_ranges:
        count = sum(1 for t in turns if ends_within(t, start, end))
        lines.append(f"swap {mmss(start)}-{mmss(end)} ({count} turn{'' if count == 1 else 's'})")
    ends = {t.get("seq"): _end(t) for t in turns}
    for seq, role in corrections.set_turns:
        at = f" [{mmss(ends[seq])}]" if ends.get(seq) is not None else ""
        lines.append(f"turn {seq}{at} = {role}")
    return lines


# --- the file ---------------------------------------------------------------------

def load(session_dir: Path) -> Corrections:
    """The recorded corrections; none if there is no file."""
    path = Path(session_dir) / CORRECTIONS_FILENAME
    if not path.is_file():
        return EMPTY
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return _from_json(raw)
    except (ValueError, KeyError, TypeError, CorrectionError) as exc:
        raise CorrectionError(
            f"{CORRECTIONS_FILENAME} in {Path(session_dir).name} cannot be read ({exc}); "
            "fix it or clear it with `confirm-speakers <session> --clear-corrections`"
        ) from exc


def _from_json(raw: Any) -> Corrections:
    if not isinstance(raw, dict) or raw.get("version") != FORMAT_VERSION:
        raise CorrectionError(f"not a version-{FORMAT_VERSION} corrections object")
    label = raw.get("interviewer_label")
    if label is not None and not isinstance(label, str):
        raise CorrectionError("interviewer_label must be a string")
    ranges = [parse_range(f"{r['from']}-{r['to']}") for r in raw.get("swap_ranges", [])]
    turns = [parse_set_turn(f"{t['seq']}={t['role']}") for t in raw.get("set_turns", [])]
    return Corrections(interviewer_label=label, swap_ranges=tuple(sorted(set(ranges))),
                       set_turns=tuple(sorted(dict(turns).items())))


def _to_json(corrections: Corrections) -> "dict[str, Any]":
    return {
        "version": FORMAT_VERSION,
        "interviewer_label": corrections.interviewer_label,
        "swap_ranges": [{"from": mmss(a), "to": mmss(b)} for a, b in corrections.swap_ranges],
        "set_turns": [{"seq": seq, "role": role} for seq, role in corrections.set_turns],
    }


def save(session_dir: Path, corrections: Corrections) -> None:
    path = Path(session_dir) / CORRECTIONS_FILENAME
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(_to_json(corrections), indent=2), encoding="utf-8")
    os.replace(tmp, path)


def clear(session_dir: Path) -> bool:
    """True if there was a file to remove."""
    path = Path(session_dir) / CORRECTIONS_FILENAME
    if not path.is_file():
        return False
    path.unlink()
    return True
