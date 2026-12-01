"""The after-meeting evidence side of an imported recording: file names, the
`evidence` state machine in session.json, speaker confirmation, and the gate
`extract` reads. Layout and bookkeeping only -- no vendor, no model.

One audio file carries both voices, so who said what has to be worked out
before anything said in it can become evidence: the audio is kept on this
laptop until the file pass has diarized it (`diarize-after`) and the operator
has confirmed who is who (`confirm-speakers`); then it is deleted.

    pending -> transcribed -> confirmed
                  (the room audio is deleted on `confirmed`, unless kept
                   on purpose; while it is kept, `undo_confirmation`
                   goes back to `transcribed`)

Between `transcribed` and `confirmed` the operator may record corrections to
the roles (`role_corrections.json`, see `app/session/role_corrections.py`);
confirmation applies them, in the order documented there, on top of each
turn's `pass_speaker`.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Optional

from app.session import role_corrections as rc
from app.session.store import METADATA_FILENAME, TRANSCRIPT_FILENAME, SegmentRecord

# The whole room on one stream: both voices, never one role's audio.
ROOM_AUDIO_STEM = "room"
ROOM_AUDIO_FILENAME = f"{ROOM_AUDIO_STEM}.wav"
# The after-meeting transcript: transcript.jsonl's record shape, with roles
# from the after-meeting pass, plus `speaker_label` and `disputed`.
EVIDENCE_TRANSCRIPT_FILENAME = "evidence.jsonl"

EVIDENCE_KEY = "evidence"
EVIDENCE_PENDING = "pending"
EVIDENCE_TRANSCRIBED = "transcribed"
EVIDENCE_CONFIRMED = "confirmed"

# Sessions recorded live on one microphone (a mode since removed) could be
# confirmed from their live roles; such a session's evidence IS its live
# transcript. Nothing writes this any more -- it is read so those sessions
# keep reading the transcript they were confirmed from.
EVIDENCE_SOURCE_KEY = "evidence_source"
EVIDENCE_SOURCE_LIVE = "live-accepted"

# Set while a confirmed session's room audio is kept on purpose
# (`confirm-speakers --confirm --keep-audio`), so its confirmation can be undone.
AUDIO_KEPT_KEY = "audio_kept"

# The transcript a session's facts were extracted from, as a fingerprint of
# every turn's seq, role and text (`facts_fingerprint`). `extract` records it;
# an undo records it first when no extract did (a session extracted before
# this key existed). `app/session/fact_visibility.py` hides the session's facts
# while the confirmed transcript differs from it.
FACTS_BASIS_KEY = "facts_basis"

# Which side wins a turn the voiceprint disputed.
DISPUTED_KEEP_LABEL = "label"
DISPUTED_VOICEPRINT = "voiceprint"

_ROLES = ("interviewer", "interviewee")
_SEGMENT_FIELDS = frozenset(f.name for f in dataclasses.fields(SegmentRecord))


class EvidenceStateError(Exception):
    """The session is not in a state where this step can run."""


# session.json's `capture` for a session whose one recording carries both
# voices. `import` writes the first; the second is what sessions recorded live
# on one microphone wrote before that mode was removed (2026-11-17), still read
# so their `extract` gate holds.
CAPTURE_ONE_RECORDING = "one-recording"
_ONE_RECORDING_CAPTURES = frozenset({CAPTURE_ONE_RECORDING, "in-person"})


def is_one_recording(meta: "dict[str, Any]") -> bool:
    """Both voices on one recording: roles come from the file pass, not from
    two separate streams."""
    return meta.get("capture") in _ONE_RECORDING_CAPTURES


def extract_refusal(meta: "dict[str, Any]") -> Optional[str]:
    """Why `extract` must not run on this session yet, or None."""
    if not is_one_recording(meta) or meta.get(EVIDENCE_KEY) == EVIDENCE_CONFIRMED:
        return None
    state = meta.get(EVIDENCE_KEY) or "unknown"
    if meta.get("capture") != CAPTURE_ONE_RECORDING:
        return (
            f"this session was recorded live on one microphone (a mode since removed) and its "
            f"speakers are not confirmed (evidence: {state}). Run `diarize-after` and then "
            f"`confirm-speakers` on it; if its room audio is gone it can no longer be confirmed, "
            f"and `forget` is the way to remove it."
        )
    return (
        f"this is an imported recording (one audio file, both voices) and its speakers are not "
        f"confirmed (evidence: {state}). Run `confirm-speakers` on it first (after `diarize-after`, "
        f"if the file pass did not finish at import)."
    )


def transcript_filename_for(meta: "dict[str, Any]") -> str:
    """The transcript evidence is built from: the confirmed after-meeting one
    for a one-recording session, the live one otherwise."""
    if (
        is_one_recording(meta)
        and meta.get(EVIDENCE_KEY) == EVIDENCE_CONFIRMED
        and meta.get(EVIDENCE_SOURCE_KEY) != EVIDENCE_SOURCE_LIVE
    ):
        return EVIDENCE_TRANSCRIPT_FILENAME
    return TRANSCRIPT_FILENAME


def unconfirmed_transcript_filename_for(meta: "dict[str, Any]") -> Optional[str]:
    """For DISPLAY only: the file pass's transcript of an imported recording
    whose speakers are not confirmed yet, or None. `render` shows it under a
    banner so the operator can read what they are about to confirm; nothing
    that builds evidence may use it -- `transcript_filename_for` is the one
    for that, and it keeps answering the (empty) live transcript here."""
    if meta.get("capture") == CAPTURE_ONE_RECORDING and meta.get(EVIDENCE_KEY) == EVIDENCE_TRANSCRIBED:
        return EVIDENCE_TRANSCRIPT_FILENAME
    return None


def segment_fields(records: "Iterable[dict[str, Any]]") -> "list[dict[str, Any]]":
    """Evidence records minus their evidence-only fields, so they load as a
    `SegmentRecord` like any live one."""
    return [{k: v for k, v in r.items() if k in _SEGMENT_FIELDS} for r in records]


def evidence_turns(session_dir: Path) -> "list[dict]":
    """The after-meeting transcript's turns as they stand, for a read-only check."""
    return _read_evidence(Path(session_dir))


def speaker_preview(session_dir: Path, *, per_role: int = 3, swap: bool = False,
                    disputed: Optional[str] = None) -> "dict[str, list[dict]]":
    """The longest few turns of each role, and every disputed turn: enough for
    the operator to recognise their own voice's words. Roles are the ones
    `confirm_speakers` would write with the same `swap` and `disputed`."""
    turns = preview_turns(session_dir, swap=swap, disputed=disputed)
    preview: "dict[str, list[dict]]" = {}
    for role in _ROLES:
        mine = [t for t in turns if t["speaker"] == role and not t.get("disputed")]
        preview[role] = sorted(sorted(mine, key=lambda t: -len(t["text"]))[:per_role], key=lambda t: t["seq"])
    preview["disputed"] = [t for t in turns if t.get("disputed")]
    return preview


def preview_turns(session_dir: Path, *, swap: bool = False, disputed: Optional[str] = None) -> "list[dict]":
    """Every turn with the role `confirm_speakers` would give it with these
    flags and the recorded corrections; once confirmed, the roles as
    confirmed (the flags it was confirmed with are not recorded per turn, so
    a recompute could show roles nobody confirmed). Writes nothing."""
    session_dir = Path(session_dir)
    turns = _read_evidence(session_dir)
    if read_meta(session_dir).get(EVIDENCE_KEY) == EVIDENCE_CONFIRMED:
        return turns
    return _corrected(turns, _load_corrections(session_dir), swap=swap, disputed=disputed)


def recorded_corrections(session_dir: Path) -> rc.Corrections:
    return _load_corrections(Path(session_dir))


def record_corrections(
    session_dir: Path,
    *,
    interviewer_label: Optional[str] = None,
    swap_ranges: "Iterable[tuple[int, int]]" = (),
    set_turns: "Iterable[tuple[int, str]]" = (),
    replace: bool = False,
) -> rc.Corrections:
    """Adds to the session's recorded corrections (or, with `replace`, puts
    these in place of them), each checked against the transcript first (a bad
    one records nothing, and with `replace` clears nothing). Confirms nothing: the
    transcript's `speaker` is rewritten to the corrected roles so a `render`
    before confirming shows them, but `pass_speaker` is never touched and
    confirmation recomputes every role from it."""
    session_dir = Path(session_dir)
    turns = _transcribed_turns(session_dir)
    current = rc.EMPTY if replace else _load_corrections(session_dir)
    updated = rc.add(current, turns, interviewer_label=interviewer_label,
                     swap_ranges=swap_ranges, set_turns=set_turns)
    rc.save(session_dir, updated)
    write_lines_atomically(session_dir / EVIDENCE_TRANSCRIPT_FILENAME, _corrected(turns, updated))
    return updated


def clear_corrections(session_dir: Path) -> bool:
    """Forgets every recorded correction; True if there were any."""
    session_dir = Path(session_dir)
    turns = _transcribed_turns(session_dir)
    removed = rc.clear(session_dir)
    write_lines_atomically(session_dir / EVIDENCE_TRANSCRIPT_FILENAME, _corrected(turns, rc.EMPTY))
    return removed


def _transcribed_turns(session_dir: Path) -> "list[dict]":
    """The transcript of a session whose roles may still change, each turn
    carrying `pass_speaker` (an older transcript gets it from `speaker`, which
    nothing has rewritten yet, before anything else is written)."""
    state = read_meta(session_dir).get(EVIDENCE_KEY)
    if state == EVIDENCE_CONFIRMED:
        raise EvidenceStateError(
            "speakers are already confirmed: run `confirm-speakers <session> --undo` first "
            "(possible only while the session still holds its audio)"
        )
    if state != EVIDENCE_TRANSCRIBED:
        raise EvidenceStateError(f"run `diarize-after` on this session first (evidence: {state or 'unknown'})")
    turns = _read_evidence(session_dir)
    if any("pass_speaker" not in t for t in turns):
        turns = [{**t, "pass_speaker": t.get("pass_speaker", t["speaker"])} for t in turns]
        write_lines_atomically(session_dir / EVIDENCE_TRANSCRIPT_FILENAME, turns)
    return turns


def _load_corrections(session_dir: Path) -> rc.Corrections:
    try:
        return rc.load(session_dir)
    except rc.CorrectionError as exc:
        raise EvidenceStateError(str(exc)) from exc


def _checked_corrections(session_dir: Path, turns: "list[dict]") -> rc.Corrections:
    """The recorded corrections, refused unless every one fits these turns:
    the file may have been written by hand, and a confirmation that deletes
    the audio is final."""
    corrections = _load_corrections(session_dir)
    try:
        rc.check(corrections, turns)
    except rc.CorrectionError as exc:
        raise EvidenceStateError(
            f"a recorded role correction does not fit this transcript ({exc}): fix {rc.CORRECTIONS_FILENAME} "
            "or clear it with `confirm-speakers <session> --clear-corrections`; nothing was confirmed"
        ) from exc
    return corrections


def _corrected(turns: "list[dict]", corrections: rc.Corrections, *, swap: bool = False,
               disputed: Optional[str] = None) -> "list[dict]":
    return rc.apply(turns, corrections, swap=swap, disputed_to_voiceprint=disputed == DISPUTED_VOICEPRINT)


def _corrections_summary(corrections: rc.Corrections) -> "dict[str, Any]":
    return {
        "interviewer_label": corrections.interviewer_label,
        "swap_ranges": [f"{rc.mmss(a)}-{rc.mmss(b)}" for a, b in corrections.swap_ranges],
        "set_turns": len(corrections.set_turns),
    }


def confirm_speakers(session_dir: Path, *, swap: bool, disputed: Optional[str],
                     keep_audio: bool = False) -> "dict[str, Any]":
    """Crash-safe by construction: each turn's role is recomputed from its
    `pass_speaker`, which nothing ever rewrites, and the recorded corrections,
    so re-running after a crash can never apply a swap twice; and a session
    already confirmed but still holding its audio (a crash before the delete,
    or audio kept with `keep_audio`) only has that audio deleted.

    `keep_audio` confirms without deleting the room audio, so the
    confirmation can still be undone (`undo_confirmation`)."""
    session_dir = Path(session_dir)
    meta = read_meta(session_dir)
    state = meta.get(EVIDENCE_KEY)
    if state == EVIDENCE_CONFIRMED:
        return _confirmed_again(session_dir, meta, keep_audio=keep_audio, swap=swap, disputed=disputed)
    if state != EVIDENCE_TRANSCRIBED:
        raise EvidenceStateError(f"run `diarize-after` on this session first (evidence: {state or 'unknown'})")
    turns = _transcribed_turns(session_dir)
    if not turns:
        raise EvidenceStateError("the after-meeting transcript is empty: nothing to confirm (the audio was kept)")
    n_disputed = sum(1 for t in turns if t.get("disputed"))
    if n_disputed and disputed not in (DISPUTED_KEEP_LABEL, DISPUTED_VOICEPRINT):
        raise EvidenceStateError(
            f"{n_disputed} disputed turn(s): choose --disputed {DISPUTED_KEEP_LABEL} "
            f"or --disputed {DISPUTED_VOICEPRINT}"
        )
    corrections = _checked_corrections(session_dir, turns)
    write_lines_atomically(session_dir / EVIDENCE_TRANSCRIPT_FILENAME,
                           _corrected(turns, corrections, swap=swap, disputed=disputed))

    decision: "dict[str, Any]" = {"swapped": swap, "disputed": disputed or DISPUTED_KEEP_LABEL,
                                  "disputed_turns": n_disputed}
    if not corrections.is_empty:
        decision["corrections"] = _corrections_summary(corrections)
    # `audio_kept` goes in the same write as the state, so a crash right
    # after it can never be mistaken for a kept-on-purpose recording.
    update_meta(session_dir, {
        EVIDENCE_KEY: EVIDENCE_CONFIRMED,
        "speakers_confirmed": decision,
        "speakers_confirmed_at": _now(),
        **({AUDIO_KEPT_KEY: True, "audio_retained": True} if keep_audio else {}),
    })
    if keep_audio:
        return {**decision, AUDIO_KEPT_KEY: True}
    _delete_room_audio(session_dir)
    return decision


def _confirmed_again(session_dir: Path, meta: "dict[str, Any]", *, keep_audio: bool, swap: bool,
                     disputed: Optional[str]) -> "dict[str, Any]":
    """`confirm` on a session already confirmed: deletes audio left behind
    (by a crash, or kept with `keep_audio`), and refuses anything else. Audio
    is not deleted on a confirm whose flags differ from the confirmation's:
    that operator means to change the roles, and the delete would make the
    old ones final."""
    room_left = (session_dir / ROOM_AUDIO_FILENAME).exists()
    was_kept = bool(meta.get(AUDIO_KEPT_KEY))
    previous = meta.get("speakers_confirmed", {})
    other_flags = previous.get("swapped", False) != swap or (
        disputed is not None and disputed != previous.get("disputed"))
    # Audio left behind by a crash counts too: a re-run with other flags
    # means to change the roles, and deleting the audio would make the old
    # ones final while the new flags are silently dropped.
    if room_left and (keep_audio or other_flags):
        raise EvidenceStateError(
            "speakers are already confirmed and the audio is still here: to change the roles run "
            "`confirm-speakers <session> --undo` first; to delete the audio and keep the roles, "
            "`confirm-speakers <session> --delete-audio`"
        )
    if _delete_room_audio(session_dir):
        return {**previous, "finished_cleanup": True, "audio_was_kept": was_kept}
    raise EvidenceStateError("speakers are already confirmed")


def undo_confirmation(session_dir: Path) -> "dict[str, Any]":
    """Back from `confirmed` to `transcribed`, possible only while the room
    audio is still there (`keep_audio`): once it is deleted the roles are
    final. Returns the confirmation that was undone. The recorded corrections
    are kept; the confirm-time flags (`--swap`, `--disputed`) are not.

    The state is written first: if the transcript rewrite after it were lost,
    the session reads as unconfirmed (and roles are recomputed at the next
    confirmation anyway), never as confirmed on roles nobody confirmed."""
    session_dir = Path(session_dir)
    meta = read_meta(session_dir)
    if meta.get(EVIDENCE_KEY) != EVIDENCE_CONFIRMED:
        raise EvidenceStateError(
            f"the speakers are not confirmed (evidence: {meta.get(EVIDENCE_KEY) or 'unknown'}): nothing to undo")
    if meta.get(EVIDENCE_SOURCE_KEY) == EVIDENCE_SOURCE_LIVE or not is_one_recording(meta):
        raise EvidenceStateError("this session was confirmed from its live roles, which cannot be undone")
    if not (session_dir / ROOM_AUDIO_FILENAME).exists():
        raise EvidenceStateError(
            f"the session's audio was deleted when its speakers were confirmed, so the confirmation is "
            f"final and cannot be undone (only `confirm-speakers --confirm --keep-audio` keeps "
            f"{ROOM_AUDIO_FILENAME} for that)"
        )
    previous = meta.get("speakers_confirmed", {})
    # Read (and check) before anything is written: a corrections file that
    # cannot be read must leave the session confirmed, not half undone.
    turns = _read_evidence(session_dir)
    corrections = _load_corrections(session_dir)
    dropped = {"speakers_confirmed", "speakers_confirmed_at", AUDIO_KEPT_KEY}
    # The confirmed transcript is what any facts were extracted from (extract
    # refuses an unconfirmed one), so it is their basis when none is recorded:
    # a later confirmation that changes a role then leaves them hidden.
    basis = meta.get(FACTS_BASIS_KEY) or facts_fingerprint(turns)
    _write_meta(session_dir, {
        **{k: v for k, v in meta.items() if k not in dropped},
        EVIDENCE_KEY: EVIDENCE_TRANSCRIBED, "audio_retained": True, "speakers_unconfirmed_at": _now(),
        FACTS_BASIS_KEY: basis,
    })
    write_lines_atomically(session_dir / EVIDENCE_TRANSCRIPT_FILENAME, _corrected(turns, corrections))
    return previous


def delete_kept_audio(session_dir: Path) -> None:
    """`confirm-speakers <s> --delete-audio`: deletes the room audio of a
    confirmed session (kept with `--keep-audio`, or left by an interrupted
    run), whatever flags it was confirmed with. It changes no role, so it is
    the one command a reminder can name for every such session; after it the
    confirmation is final."""
    session_dir = Path(session_dir)
    meta = read_meta(session_dir)
    if meta.get(EVIDENCE_KEY) != EVIDENCE_CONFIRMED:
        raise EvidenceStateError(
            f"the speakers are not confirmed (evidence: {meta.get(EVIDENCE_KEY) or 'unknown'}): confirm them "
            "with `confirm-speakers <session> --confirm`, which deletes the audio")
    if not _delete_room_audio(session_dir):
        raise EvidenceStateError(f"no {ROOM_AUDIO_FILENAME} here: the audio was already deleted")


def sessions_holding_audio(sessions_root: Path) -> "tuple[str, ...]":
    """Confirmed sessions under `sessions_root` that still hold their room
    audio, oldest first: kept on purpose, or left by an interrupted delete.
    Session ids only. A session not confirmed yet needs its audio and is not
    one of these."""
    root = Path(sessions_root)
    if not root.is_dir():
        return ()
    held = []
    for session_dir in sorted(p for p in root.iterdir() if p.is_dir() and not p.name.startswith(".")):
        if not (session_dir / ROOM_AUDIO_FILENAME).is_file():
            continue
        try:
            meta = read_meta(session_dir)
        except (EvidenceStateError, OSError):
            continue
        if isinstance(meta, dict) and meta.get(EVIDENCE_KEY) == EVIDENCE_CONFIRMED:
            held.append(session_dir.name)
    return tuple(held)


def facts_fingerprint(records: "Iterable[dict[str, Any]]") -> str:
    """What a session's facts depend on in its transcript: every segment's
    seq, role and text, in order. Not its timings or engine fields, which no
    fact cites. Holds no text itself (a hash)."""
    rows = [[r.get("seq"), r.get("speaker"), r.get("text")] for r in records
            if isinstance(r, dict) and r.get("kind", "segment") == "segment"]
    return hashlib.sha256(json.dumps(rows, ensure_ascii=False, separators=(",", ":")).encode("utf-8")).hexdigest()


def record_facts_basis(session_dir: Path, records: "Iterable[dict[str, Any]]") -> None:
    """After `extract`: these records are what this session's facts came
    from. Only an imported recording's confirmed transcript can change under
    its facts, so a live session records nothing."""
    session_dir = Path(session_dir)
    meta = read_meta(session_dir)
    if transcript_filename_for(meta) != EVIDENCE_TRANSCRIPT_FILENAME:
        return
    update_meta(session_dir, {FACTS_BASIS_KEY: facts_fingerprint(records)})


def _delete_room_audio(session_dir: Path) -> bool:
    """True if there was audio to delete. The only reason it was kept is gone."""
    room = session_dir / ROOM_AUDIO_FILENAME
    existed = room.exists()
    if existed:
        room.unlink()
    meta = read_meta(session_dir)
    _write_meta(session_dir, {**{k: v for k, v in meta.items() if k != AUDIO_KEPT_KEY}, "audio_retained": False})
    return existed


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _read_evidence(session_dir: Path) -> "list[dict]":
    path = session_dir / EVIDENCE_TRANSCRIPT_FILENAME
    if not path.is_file():
        raise EvidenceStateError(f"no {EVIDENCE_TRANSCRIPT_FILENAME}: run `diarize-after` on this session first")
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def read_meta(session_dir: Path) -> "dict[str, Any]":
    path = session_dir / METADATA_FILENAME
    if not path.is_file():
        raise EvidenceStateError(f"no {METADATA_FILENAME} in {session_dir}")
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise EvidenceStateError(f"{METADATA_FILENAME} in {session_dir} is not valid JSON") from exc


def update_meta(session_dir: Path, patch: "dict[str, Any]") -> None:
    _write_meta(session_dir, {**read_meta(session_dir), **patch})


def _write_meta(session_dir: Path, meta: "dict[str, Any]") -> None:
    path = session_dir / METADATA_FILENAME
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(meta, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def write_lines_atomically(path: Path, records: "list[dict]") -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records), encoding="utf-8")
    os.replace(tmp, path)
