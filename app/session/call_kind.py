"""Which recorded calls are interviews (2026-12-07).

A call started as "transcript only" (a sales or partner call, say) carries
`"transcript_only": true` in its metadata. It is recorded with no coach and
kept out of everything that reads interviews: extraction, coverage, prep,
missed questions, synthesis, the hub and the research tools of the MCP
server. The MCP tool `get_transcript` is the one reader of these calls.

This is the single seam for that split. A reader of interviews lists them with
`interview_ids`, never with `list_session_ids`; `forget` and the browser
allowlists that must reach every session keep `list_session_ids`.

A session whose metadata cannot be read counts as an interview: the mark is
opt-in, so an unreadable file can never expose a call to `get_transcript`.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping

from app.session.evidence import EvidenceStateError, read_meta
from app.session.reader import list_session_ids

TRANSCRIPT_ONLY_KEY = "transcript_only"


def is_transcript_only(meta: "Mapping[str, Any]") -> bool:
    """Only an explicit `True` marks a call; any other value is an interview."""
    return meta.get(TRANSCRIPT_ONLY_KEY) is True


def session_is_transcript_only(session_dir: Path) -> bool:
    try:
        meta = read_meta(Path(session_dir))
    except (EvidenceStateError, OSError):
        return False
    return isinstance(meta, dict) and is_transcript_only(meta)


def interview_ids(sessions_root: Path) -> "tuple[str, ...]":
    """`list_session_ids` without the transcript-only calls, newest first."""
    root = Path(sessions_root)
    return tuple(sid for sid in list_session_ids(root) if not session_is_transcript_only(root / sid))


def transcript_only_ids(sessions_root: Path) -> "tuple[str, ...]":
    """The transcript-only calls under a node, newest first."""
    root = Path(sessions_root)
    return tuple(sid for sid in list_session_ids(root) if session_is_transcript_only(root / sid))
