"""Two one-line reminders printed where the operator looks after a call
(`extract`, `extract --all`, `standing`, `prep`): sessions that still hold
their recording, and sessions whose facts are hidden. Session ids and counts
only -- never a name, a claim or a quote -- and each line carries the
command that resolves it.
"""

from __future__ import annotations

from pathlib import Path
from typing import Iterable, Optional

from app.session import evidence as ev
from app.session import fact_visibility as fv

WHY = {fv.UNCONFIRMED: "speakers not confirmed", fv.CHANGED: "roles changed since extraction"}


def _project_flag(project: str) -> str:
    return f" --project {project}" if project else ""


def kept_audio_line(sessions_root: "Path | str", *, project: str = "") -> Optional[str]:
    """Confirmed sessions still holding `room.wav`, and the one command that
    deletes it (`confirm-speakers <s> --delete-audio`, whatever flags the
    session was confirmed with). None when there are none."""
    held = ev.sessions_holding_audio(Path(sessions_root))
    if not held:
        return None
    target = held[0] if len(held) == 1 else "<session>"
    return (f"{len(held)} session(s) still hold their recording: {', '.join(held)}. Delete it: "
            f"python -m app confirm-speakers {target} --delete-audio{_project_flag(project)}")


def _extract_command(target: str, flag: str) -> str:
    return f"python -m app extract {target}{flag}"


def _confirm_command(target: str, flag: str) -> str:
    return f"python -m app confirm-speakers {target}{flag}"


def _confirm_clause(target: str, flag: str, *, others: bool) -> str:
    return (f", once the speakers are confirmed (`{_confirm_command(target, flag)}`"
            f"{' and the others' if others else ''}; confirmed with the roles they came "
            f"from, they come back with no extraction)")


def hidden_facts_line(facts: Iterable, sessions_root: "Path | str", *, project: str = "") -> Optional[str]:
    """`facts`: the whole corpus, hidden rows included. None when nothing is
    hidden."""
    counts = fv.hidden_fact_counts(facts, sessions_root)
    if not counts:
        return None
    flag = _project_flag(project)
    listed = ", ".join(f"{sid} ({n} facts, {WHY[why]})" for sid, (n, why) in counts.items())
    line = (f"Facts hidden from {len(counts)} session(s) whose transcript is no longer the one they were "
            f"extracted from: {listed}. `{_extract_command('<session>', flag)}` brings them back")
    unconfirmed = [sid for sid, (_n, why) in counts.items() if why == fv.UNCONFIRMED]
    if unconfirmed:
        line += _confirm_clause(unconfirmed[0], flag, others=len(unconfirmed) > 1)
    return line + "."


def hidden_session(session_id: str, facts: int, why: str, *, project: str = "") -> "dict[str, object]":
    """One session's hidden facts, for a page about that session (the hub):
    how many, why (`fv.UNCONFIRMED` or `fv.CHANGED`, and in words), the
    commands that bring them back in the order to run them, and the sentence
    `hidden_facts_line` words them with. A count and commands only."""
    flag = _project_flag(project)
    extract = _extract_command(session_id, flag)
    commands = [extract]
    remedy = f"`{extract}` brings them back"
    if why == fv.UNCONFIRMED:
        commands.insert(0, _confirm_command(session_id, flag))
        remedy += _confirm_clause(session_id, flag, others=False)
    return {"facts": facts, "reason": why, "why": WHY[why], "commands": commands, "remedy": remedy + "."}


def print_lines(*lines: Optional[str]) -> None:
    shown = [line for line in lines if line]
    if shown:
        print()
        for line in shown:
            print(line)
