"""`diarize-after` and `confirm-speakers`: the steps between importing a
recording (one audio file, both voices) and `extract`.

    import <audio>      the audio is kept as room.wav; evidence pending
    diarize-after       file pass + voiceprint cross-check -> evidence.jsonl
    confirm-speakers    the operator says who is who (app/confirm_speakers_cli.py)
    extract             refuses until confirmed, then reads evidence.jsonl
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Callable

from app import confirm_speakers_cli

ASYNC_ENGINE_NAME = "soniox-async-diarized"
LOW_COVERAGE = 0.8


def add_parsers(subparsers, add_project_argument: Callable[[argparse.ArgumentParser], None]) -> None:
    diarize = subparsers.add_parser(
        "diarize-after",
        help=(
            "Imported recordings: transcribe the kept audio with the diarizing file "
            "pass and cross-check every turn with the voiceprint (needs "
            "SONIOX_API_KEY; the uploaded copy is deleted from the vendor afterwards)"
        ),
    )
    diarize.add_argument("session", help="Session id or a full path to a session directory")
    add_no_voiceprint_argument(diarize)
    add_project_argument(diarize)

    confirm_speakers_cli.add_parser(subparsers, add_project_argument)


def add_no_voiceprint_argument(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--no-voiceprint", action="store_true",
        help="run the file pass even though the voiceprint model is missing: roles are then the raw "
             "engine labels, with nothing to catch a stretch where they flip (without this flag a "
             "missing model stops the command before anything is uploaded)",
    )


def voiceprint_refusal(reason: str) -> str:
    """Why the file pass will not run without the voiceprint, and the two ways on."""
    return (
        f"the voiceprint model is not available ({reason}). Without it nothing checks the file "
        "pass's speaker labels, and on a real recording they can flip for whole stretches. "
        "Run `python -m app fetch-voiceprint-model` once (about 25 MB), then run this again; "
        "or pass --no-voiceprint to go ahead without the check."
    )


def run_diarize_after(session_dir: Path, *, client_factory=None, embedder_loader=None, enrol_s=None,
                      allow_no_voiceprint: bool = False) -> int:
    from app.stt import evidence_pass, voiceprint
    from benchmark.engines import soniox_async

    client_factory = client_factory or soniox_async.SonioxAsyncClient.from_env
    embedder_loader = embedder_loader or voiceprint.load_embedder
    # The model is checked first, before the client is even built: a refusal
    # here must come before anything could be uploaded or billed.
    embedder, reason = embedder_loader()
    if embedder is None and not allow_no_voiceprint:
        print(f"ERROR: {voiceprint_refusal(reason)} Nothing was uploaded.", file=sys.stderr)
        return 1
    try:
        client = client_factory()
    except soniox_async.SonioxAsyncConfigError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    if embedder is None:
        print(f"WARNING: voiceprint check off (--no-voiceprint; {reason}); no turn can be flagged as disputed.",
              file=sys.stderr)

    print("Uploading the recording for the file pass (the vendor copy is deleted afterwards)...")
    try:
        summary = evidence_pass.run_evidence_pass(
            session_dir, transcribe=client.transcribe_file, embedder=embedder,
            engine=ASYNC_ENGINE_NAME,
            enrol_s=enrol_s if enrol_s is not None else evidence_pass.ENROL_S,
            min_turn_s=evidence_pass.MIN_TURN_S,
        )
    except (evidence_pass.EvidencePassError, soniox_async.SonioxAsyncError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    print(
        f"Evidence transcript written: {summary['turns']} turns, "
        f"{summary['disputed']} disputed by the voiceprint."
    )
    failures = getattr(client, "cleanup_failures", [])
    if failures:
        print(
            "WARNING: the vendor did not confirm deleting: " + ", ".join(failures)
            + ". Delete them from the Soniox console.",
            file=sys.stderr,
        )
    if summary.get("coverage", 1.0) < LOW_COVERAGE:
        print(
            f"WARNING: the transcript reaches only {summary['coverage']:.0%} of the recording. Check it in "
            "`confirm-speakers` before confirming: confirming deletes the audio.",
            file=sys.stderr,
        )
    print(f"Next: python -m app confirm-speakers {session_dir.name}")
    return 0


def run_confirm_speakers(session_dir: Path, args: argparse.Namespace, *, context_dir=None) -> int:
    return confirm_speakers_cli.run(session_dir, args, context_dir=context_dir)
