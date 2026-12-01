"""`confirm-speakers`: the operator checks who said what in an imported
recording, corrects it where the file pass got it wrong, and confirms it.

    confirm-speakers <s>                         show (writes nothing)
    confirm-speakers <s> --swap-range a-b ...    record corrections, then show
    confirm-speakers <s> --list-corrections      the recorded corrections
    confirm-speakers <s> --clear-corrections     forget them
    confirm-speakers <s> --confirm               confirm; the kept audio is deleted
    confirm-speakers <s> --confirm --keep-audio  confirm, keeping the audio
    confirm-speakers <s> --undo                  back to unconfirmed, while the audio is kept
    confirm-speakers <s> --delete-audio          delete the kept audio, keeping the confirmed roles

Recording a correction never confirms: the operator reads the corrected
preview first, then confirms in a separate run. The order in which the
corrections, `--disputed` and `--swap` are applied is in
`app/session/role_corrections.py`.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Callable, Optional

from app.session import evidence as ev
from app.session import fact_visibility
from app.session import role_corrections as rc
from app.session import role_windows

PREVIEW_PER_ROLE = 4
PREVIEW_TEXT_CHARS = 110
_USAGE_ERROR = 2
_EVERY_TURN = (0, 10 ** 9)


def add_parser(subparsers, add_project_argument: Callable[[argparse.ArgumentParser], None]) -> None:
    confirm = subparsers.add_parser(
        "confirm-speakers",
        help=(
            "Imported recordings: show who said what after `diarize-after`, correct it by time range, "
            "by turn or by engine label, and confirm it (deletes the kept audio). Without --confirm "
            "it only shows."
        ),
    )
    confirm.add_argument("session", help="Session id or a full path to a session directory")
    confirm.add_argument("--confirm", action="store_true", help="record the confirmation (otherwise only show)")
    confirm.add_argument("--swap", action="store_true",
                         help="the first voice was NOT you: exchange interviewer and interviewee everywhere "
                              "(applied after the swap ranges, before --set-turn)")
    confirm.add_argument("--disputed", choices=(ev.DISPUTED_KEEP_LABEL, ev.DISPUTED_VOICEPRINT),
                         help="for turns the voiceprint disputed: keep the file pass's label, or side with the voiceprint")
    confirm.add_argument("--keep-audio", action="store_true",
                         help="with --confirm: keep the session's copy of the audio, so the confirmation "
                              "can still be undone (it is a full recording of a real person: run --confirm "
                              "again without this flag to delete it)")
    confirm.add_argument("--undo", action="store_true",
                         help="revert a confirmation to unconfirmed, keeping the recorded corrections; "
                              "only while the audio is still kept (--keep-audio)")
    confirm.add_argument("--delete-audio", action="store_true",
                         help="delete the audio a confirmed session still holds (kept with --keep-audio), "
                              "keeping the roles it was confirmed with; the confirmation is then final")
    _add_correction_arguments(confirm)
    add_project_argument(confirm)


def _argparse_type(parse):
    def convert(text: str):
        try:
            return parse(text)
        except rc.CorrectionError as exc:
            raise argparse.ArgumentTypeError(str(exc)) from exc
    convert.__name__ = parse.__name__
    return convert


def _add_correction_arguments(parser: argparse.ArgumentParser) -> None:
    group = parser.add_argument_group(
        "role corrections (recorded in the session's role_corrections.json; they confirm nothing)")
    group.add_argument(
        "--swap-range", dest="swap_ranges", action="append", metavar="MM:SS-MM:SS",
        type=_argparse_type(rc.parse_range),
        help="exchange the roles of every turn that ENDS in this stretch (its [mm:ss] in the preview), "
             "both ends included; repeatable",
    )
    group.add_argument(
        "--set-turn", dest="set_turns", action="append", metavar="SEQ=ROLE",
        type=_argparse_type(rc.parse_set_turn),
        help="give one turn its role, interviewer or interviewee, whatever else says; repeatable "
             "(the seq is the first column of --turns)",
    )
    group.add_argument(
        "--interviewer-label", metavar="LABEL",
        help="the file pass's own speaker label that is you, the interviewer (instead of the first "
             "voice heard); every other label is the interviewee",
    )
    group.add_argument("--list-corrections", action="store_true", help="show the recorded corrections")
    group.add_argument(
        "--turns", nargs="?", const=_EVERY_TURN, metavar="MM:SS-MM:SS", type=_argparse_type(rc.parse_range),
        help="list every turn (or those that end in this stretch) with its seq, end time and role as "
             "it would be confirmed, to find what to correct",
    )
    group.add_argument("--clear-corrections", action="store_true",
                       help="forget every recorded correction (given with new ones, they replace the old in one step)")


def _adds_corrections(args: argparse.Namespace) -> bool:
    return bool(args.swap_ranges or args.set_turns or args.interviewer_label is not None)


def _conflict(args: argparse.Namespace) -> Optional[str]:
    changes = _adds_corrections(args) or args.clear_corrections
    if args.keep_audio and not args.confirm:
        return "--keep-audio only goes with --confirm"
    others = (args.confirm, args.swap, args.disputed is not None, changes, args.list_corrections,
              args.turns is not None)
    if args.undo and any(others):
        return "--undo takes no other flag: undo first, then correct, look and confirm again"
    if args.delete_audio and (args.undo or args.keep_audio or any(others)):
        return "--delete-audio takes no other flag: it deletes the kept audio and changes no role"
    if args.confirm and changes:
        return ("record corrections and confirm in two runs: record them, read the preview it prints, "
                "then confirm with --confirm")
    listing = [flag for flag, given in (("--list-corrections", args.list_corrections),
                                        ("--turns", args.turns is not None)) if given]
    if listing and (changes or args.confirm or len(listing) > 1):
        return f"{listing[0]} only lists: give it on its own"
    return None


def run(session_dir: Path, args: argparse.Namespace, *, context_dir: Optional[Path] = None) -> int:
    """`context_dir` is where `extract` writes this session's facts; given,
    an undo or a confirmation of a session already extracted says so."""
    conflict = _conflict(args)
    if conflict is not None:
        print(f"ERROR: {conflict}", file=sys.stderr)
        return _USAGE_ERROR
    try:
        if args.list_corrections:
            return _list(session_dir)
        if args.turns is not None:
            return _list_turns(session_dir, args)
        if args.clear_corrections or _adds_corrections(args):
            _record(session_dir, args)
            _refresh_rendered_document(session_dir, context_dir, "the corrected (still unconfirmed) speakers")
            return _show(session_dir, args, recorded=True)
        if args.undo:
            return _undo(session_dir, context_dir)
        if args.delete_audio:
            ev.delete_kept_audio(session_dir)
            print(f"Audio deleted ({ev.ROOM_AUDIO_FILENAME}); the confirmed roles are unchanged, and the "
                  "confirmation is now final.")
            return 0
        if not args.confirm:
            return _show(session_dir, args)
        return _confirm(session_dir, args, context_dir)
    except (ev.EvidenceStateError, rc.CorrectionError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


def _list(session_dir: Path) -> int:
    lines = rc.describe(ev.recorded_corrections(session_dir), ev.evidence_turns(session_dir))
    if not lines:
        print("No role corrections recorded for this session.")
        return 0
    print("Role corrections recorded:")
    for line in lines:
        print(f"  {line}")
    return 0


def _is_confirmed(session_dir: Path) -> bool:
    return ev.read_meta(session_dir).get(ev.EVIDENCE_KEY) == ev.EVIDENCE_CONFIRMED


def _list_turns(session_dir: Path, args: argparse.Namespace) -> int:
    start, end = args.turns
    turns = [t for t in ev.preview_turns(session_dir, swap=args.swap, disputed=args.disputed)
             if rc.ends_within(t, start, end)]
    scope = "" if args.turns == _EVERY_TURN else f" ending {rc.mmss(start)}-{rc.mmss(end)}"
    as_what = "role as confirmed" if _is_confirmed(session_dir) else "role as it would be confirmed"
    print(f"{len(turns)} turn(s){scope}: seq, end time, {as_what}, the first words")
    for turn in turns:
        mark = "  (disputed)" if turn.get("disputed") else ""
        print(f"  {turn['seq']:>4} [{rc.mmss(turn['audio_end_s'])}] {turn['speaker'].upper()} "
              f"{_clip(turn['text'])}{mark}")
    return 0


def _record(session_dir: Path, args: argparse.Namespace) -> None:
    """With --clear-corrections and new ones, the new ones REPLACE the old in
    one write, checked first: a bad new one leaves the old ones in place."""
    if not _adds_corrections(args):
        removed = ev.clear_corrections(session_dir)
        print("Role corrections cleared." if removed else "No role corrections were recorded; nothing to clear.")
        return
    record = ev.record_corrections(
        session_dir, interviewer_label=args.interviewer_label,
        swap_ranges=args.swap_ranges or (), set_turns=args.set_turns or (),
        replace=args.clear_corrections,
    )
    done = "Earlier corrections cleared; recorded" if args.clear_corrections else "Recorded"
    print(f"{done}. {len(rc.describe(record, ev.evidence_turns(session_dir)))} correction(s) on file.")


def _show(session_dir: Path, args: argparse.Namespace, *, recorded: bool = False) -> int:
    turns = ev.preview_turns(session_dir, swap=args.swap, disputed=args.disputed)
    preview = ev.speaker_preview(session_dir, per_role=PREVIEW_PER_ROLE, swap=args.swap, disputed=args.disputed)
    _print_corrections(session_dir, turns)
    _print_preview(preview)
    _print_windows(turns, session_dir.name)
    if _is_confirmed(session_dir):
        return _print_confirmed_footer(session_dir, args)
    print(f"\nNothing confirmed{', the corrections are recorded' if recorded else ''}. "
          "If these roles are right, confirm with:")
    flags = " --swap" if args.swap else ""
    if preview["disputed"]:
        flags += f" --disputed {args.disputed or f'{ev.DISPUTED_KEEP_LABEL}|{ev.DISPUTED_VOICEPRINT}'}"
    print(f"  python -m app confirm-speakers {session_dir.name} --confirm{flags}")
    print("If a stretch is the wrong way round, record it with --swap-range mm:ss-mm:ss, or one turn "
          "with --set-turn <seq>=interviewer|interviewee, or say which engine label is you with "
          "--interviewer-label; then look again. Recording one confirms nothing.")
    return 0


def _print_confirmed_footer(session_dir: Path, args: argparse.Namespace) -> int:
    """A confirmed session shows its roles as confirmed; the flags given to
    look change nothing, and the next step is an undo or the delete, never a
    fresh confirmation."""
    meta = ev.read_meta(session_dir)
    print(f"\nSpeakers are already confirmed ({meta.get('speakers_confirmed_at', 'date not recorded')}); "
          "these are the confirmed roles.")
    if args.swap or args.disputed:
        print("(--swap and --disputed change nothing on a confirmed session.)")
    if (session_dir / ev.ROOM_AUDIO_FILENAME).exists():
        print(f"The audio is still kept. To change the roles: python -m app confirm-speakers {session_dir.name} --undo")
        print(f"To delete the audio and keep these roles: python -m app confirm-speakers {session_dir.name} "
              "--delete-audio")
    else:
        print("The audio was deleted, so this confirmation is final.")
    return 0


def _print_corrections(session_dir: Path, turns: "list[dict]") -> None:
    lines = rc.describe(ev.recorded_corrections(session_dir), turns)
    if lines:
        print("CORRECTIONS RECORDED (applied below):")
        for line in lines:
            print(f"  {line}")
    changed = sum(1 for t in turns if t["speaker"] != t.get("pass_speaker", t["speaker"]))
    if changed:
        print(f"{changed} of {len(turns)} turns differ from the file pass's roles.")


def _confirm(session_dir: Path, args: argparse.Namespace, context_dir: Optional[Path]) -> int:
    decision = ev.confirm_speakers(session_dir, swap=args.swap, disputed=args.disputed, keep_audio=args.keep_audio)
    if decision.get("finished_cleanup"):
        print("Speakers were already confirmed; the kept audio is now deleted." if decision.get("audio_was_kept")
              else "Speakers were already confirmed; the audio left by an interrupted run is now deleted.")
        return 0
    applied = " Recorded role corrections applied." if "corrections" in decision else ""
    print(
        f"Speakers confirmed (swapped: {'yes' if decision['swapped'] else 'no'}; "
        f"{decision['disputed_turns']} disputed turn(s) went to the {decision['disputed']} side).{applied}"
    )
    if decision.get(ev.AUDIO_KEPT_KEY):
        print(f"Audio kept ({ev.ROOM_AUDIO_FILENAME}): `confirm-speakers {session_dir.name} --undo` reverts this "
              f"confirmation; `confirm-speakers {session_dir.name} --delete-audio` deletes the audio.")
    else:
        print("Kept audio deleted.")
    _refresh_rendered_document(session_dir, context_dir, "the confirmed speakers")
    if not _was_extracted(session_dir, context_dir):
        print(f"Next: python -m app extract {session_dir.name}")
    elif fact_visibility.hidden_reason(session_dir) is None:
        print("Its facts were extracted from these same roles, so they are shown again as they were.")
    else:
        _warn_hidden(session_dir, "were extracted from other roles than these")
    return 0


def _undo(session_dir: Path, context_dir: Optional[Path]) -> int:
    previous = ev.undo_confirmation(session_dir)
    flags = (" --swap" if previous.get("swapped") else "") + (
        f" --disputed {previous['disputed']}" if previous.get("disputed_turns") else "")
    print("Confirmation undone: the speakers are unconfirmed again, and the recorded corrections are kept.")
    print(f"It had been confirmed with:{flags or ' no flags'}. Those flags are not kept; give them again "
          f"when you confirm.")
    _refresh_rendered_document(session_dir, context_dir, "the unconfirmed speakers")
    if _was_extracted(session_dir, context_dir):
        _warn_hidden(session_dir, "were extracted from the roles just undone")
    print(f"Next: python -m app confirm-speakers {session_dir.name}   (look, correct, then --confirm)")
    return 0


def _refresh_rendered_document(session_dir: Path, context_dir: Optional[Path], roles: str) -> None:
    """A `transcript.md` rendered before the roles changed (a correction, a
    confirmation, an undo) shows the old ones: after --swap, every line under
    the wrong role; after an undo, confirmed roles on an unconfirmed session.
    It is re-rendered; if that fails it is removed, so a wrong document never
    outlives the change. None rendered: none made."""
    from app.session import render

    doc = session_dir / render.TRANSCRIPT_DOC_FILENAME
    if not doc.is_file():
        return
    try:
        render.write_rendered_transcript(session_dir, context_dir=context_dir)
        print(f"Rendered transcript updated to {roles}: {doc}")
        return
    except Exception as exc:  # noqa: BLE001 -- the role change is recorded; only the document is at stake
        print(f"WARNING: could not re-render {doc.name} ({type(exc).__name__}); removing it, as it shows "
              f"the old roles. Run `python -m app render {session_dir.name}` again.", file=sys.stderr)
    try:
        doc.unlink()
    except OSError as exc:
        print(f"ERROR: could not remove the stale {doc} ({type(exc).__name__}): delete it by hand.",
              file=sys.stderr)


def _was_extracted(session_dir: Path, context_dir: Optional[Path]) -> bool:
    """True if this session has rows in the corpus or an extraction log,
    hidden or not."""
    if context_dir is None:
        return False
    from app import extract_all
    from app.coach.corpus import CorpusValidationError

    try:
        return session_dir.name in extract_all.extracted_session_ids(Path(context_dir))
    except CorpusValidationError as exc:
        print(f"WARNING: could not check whether this session was already extracted ({exc}).", file=sys.stderr)
        return False


def _warn_hidden(session_dir: Path, when: str) -> None:
    """The facts stay on disk, hidden from every reader
    (`app/session/fact_visibility.py`), until a confirmation with the same
    roles shows them again or `extract` replaces them."""
    print(
        f"WARNING: this session was already extracted: its facts (and rejections and demotions) {when}, "
        f"so they are hidden from the coach, the hub, MCP and prep (kept on disk). Confirmed with the roles "
        f"they came from, they are shown again; with any other roles, run `python -m app extract "
        f"{session_dir.name}` (or `extract --all`) once the speakers are confirmed, to replace them.",
        file=sys.stderr,
    )


def _print_preview(preview: "dict[str, list[dict]]") -> None:
    for role in ("interviewer", "interviewee"):
        label = "INTERVIEWER (should be you)" if role == "interviewer" else "INTERVIEWEE"
        print(f"\n{label}:")
        for turn in preview[role]:
            print(_line(turn))
    if preview["disputed"]:
        print(f"\nDISPUTED by the voiceprint ({len(preview['disputed'])}), shown with the role they get as shown:")
        for turn in preview["disputed"]:
            print(f"{_line(turn)}   [{turn['speaker']}]")


def _print_windows(turns: "list[dict]", session_name: str) -> None:
    """One line from each side for every window, so a swapped stretch shows
    when read down the list. It shows; it never judges a window."""
    window_min = f"{role_windows.WINDOW_S / 60:g}"
    print(f"\nEVERY {window_min} MINUTES, the longest turn of each side (read down the list: a stretch "
          "where the two sides look swapped shows here):")
    for window in role_windows.sample_windows(turns):
        print(f"  {rc.mmss(window.start_s)}-{rc.mmss(window.end_s)}")
        for role in role_windows.ROLES:
            turn = window.turns.get(role)
            said = (f"[{rc.mmss(turn['audio_end_s'])}] {_clip(turn['text'])}" if turn is not None
                    else "(said nothing in this window)")
            print(f"    {role.upper()} {said}")
    changes, minutes = role_windows.role_changes(turns)
    per_minute = changes / minutes if minutes > 0 else 0.0
    print(f"role changes: {changes} over {minutes:.1f} min ({per_minute:.1f} per minute)")
    print(f"Every turn with its seq: python -m app confirm-speakers {session_name} --turns "
          f"(or read it whole: python -m app render {session_name})")


def _clip(text: str) -> str:
    return text if len(text) <= PREVIEW_TEXT_CHARS else text[:PREVIEW_TEXT_CHARS - 1] + "…"


def _line(turn: dict) -> str:
    return f"  [{rc.mmss(turn['audio_end_s'])}] {_clip(turn['text'])}"
