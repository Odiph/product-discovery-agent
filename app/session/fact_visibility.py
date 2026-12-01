"""Which sessions' extracted facts are hidden, and why.

**The rule.** An imported recording (one audio file, both voices) contributes
its facts, rejections and demotions to a reader only while

1. its speakers are confirmed (`evidence.extract_refusal` is None), and
2. its confirmed transcript is the one they were extracted from: the
   fingerprint of every turn's seq, role and text equals the
   `evidence.FACTS_BASIS_KEY` recorded by `extract` (or, for a session
   extracted before that key existed, by the undo that unconfirmed it).

So an undo hides them at once; a re-confirm that gives every turn the role
it had shows them again, with no new call, because they are exactly the
facts that transcript gives; a re-confirm that changes any role (a swap, a
corrected range or turn, the other disputed side) keeps them hidden until
`extract <session>` replaces them. Nothing is deleted: the files keep every
row, the writers and `forget` read them all (`include_hidden=True`).

A live session (two streams, roles from the streams) is never hidden: its
transcript only grows, and its roles never change. Nor is a session whose
directory is not found (archived or moved), whose session.json cannot be
read, or that was never confirmed AND never undone (a legacy in-person
recording extracted before `extract` had its gate): hiding needs positive
evidence that the facts no longer fit, an undo or a basis that differs.

Where the sessions are: `sessions/` beside the node's `context/`, the
layout every project node and the default config share.
"""

from __future__ import annotations

from pathlib import Path
from typing import Iterable, Mapping, Optional

from app.session import evidence as ev
from app.session.reader import MalformedRecordError, read_session

UNCONFIRMED = "unconfirmed"
"""The speakers are not confirmed (an undo, or never confirmed)."""
CHANGED = "changed"
"""Confirmed, on a transcript other than the one the facts came from."""

SESSIONS_DIR_NAME = "sessions"


def default_sessions_root(context_dir: "Path | str") -> Path:
    return Path(context_dir).parent / SESSIONS_DIR_NAME


def _plain_name(session_id: object) -> bool:
    return (isinstance(session_id, str) and session_id not in ("", ".", "..")
            and "/" not in session_id and "\\" not in session_id and ":" not in session_id)


UNCONFIRMED_AT_KEY = "speakers_unconfirmed_at"
"""Written by every undo, kept by a later confirmation."""


def hidden_reason(session_dir: Path) -> Optional[str]:
    """`UNCONFIRMED`, `CHANGED`, or None when the session's facts are shown.

    Only positive evidence hides: an undo (`UNCONFIRMED_AT_KEY`, or the basis
    it records), or a basis that the confirmed transcript no longer matches.
    A session never confirmed and never undone (a legacy in-person recording
    extracted before the gate) is shown, as is one whose session.json cannot
    be opened."""
    session_dir = Path(session_dir)
    try:
        if not (session_dir / "session.json").is_file():
            return None
        meta = ev.read_meta(session_dir)
    except (ev.EvidenceStateError, OSError):
        return None
    if not isinstance(meta, dict) or not ev.is_one_recording(meta):
        return None
    basis = meta.get(ev.FACTS_BASIS_KEY)
    undone = UNCONFIRMED_AT_KEY in meta or isinstance(basis, str)
    if ev.extract_refusal(meta) is not None:
        return UNCONFIRMED if undone else None
    if ev.transcript_filename_for(meta) != ev.EVIDENCE_TRANSCRIPT_FILENAME:
        return None
    if not isinstance(basis, str):
        # Undone before a basis was recorded (the code before this one), then
        # confirmed again: nothing says which roles its facts came from.
        return CHANGED if UNCONFIRMED_AT_KEY in meta else None
    try:
        # Read as `extract` reads it (a truncated final line dropped), so the
        # basis it recorded and this fingerprint can never disagree on that.
        records = read_session(session_dir, transcript_filename=ev.EVIDENCE_TRANSCRIPT_FILENAME)
        current = ev.facts_fingerprint(records.records_of_kind("segment"))
    except (ev.EvidenceStateError, MalformedRecordError, OSError, ValueError):
        # A basis is on record and the transcript it names cannot be read:
        # nothing shows the facts still fit it.
        return CHANGED
    return None if current == basis else CHANGED


def hidden_sessions(sessions_root: "Path | str", session_ids: Iterable[object]) -> "dict[str, str]":
    """session id -> why its facts are hidden, for the ids that are."""
    root = Path(sessions_root)
    hidden: "dict[str, str]" = {}
    for session_id in set(session_ids):
        if not _plain_name(session_id):
            continue
        reason = hidden_reason(root / session_id)
        if reason is not None:
            hidden[session_id] = reason
    return hidden


def visible_rows(context_dir: "Path | str", rows: "Iterable[Mapping]") -> "tuple":
    """Rows keyed by `session_id` (rejections, demotions) minus the hidden
    sessions'."""
    rows = tuple(rows)
    hidden = hidden_sessions(default_sessions_root(context_dir), (r.get("session_id") for r in rows))
    return tuple(r for r in rows if r.get("session_id") not in hidden)


def hidden_fact_counts(facts: Iterable, sessions_root: "Path | str") -> "dict[str, tuple[int, str]]":
    """session id -> (facts hidden, why), for `standing`. `facts` is the
    whole corpus, hidden rows included (`load_facts(..., include_hidden=True)`)."""
    facts = tuple(facts)
    hidden = hidden_sessions(sessions_root, (f.session_id for f in facts))
    return {sid: (sum(1 for f in facts if f.session_id == sid), why) for sid, why in sorted(hidden.items())}
