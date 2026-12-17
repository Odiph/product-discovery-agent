"""Moving one recorded call to another project: the call-done card's "File
under" and `python -m app move-call` (UX redesign phase 3, revised 2026-12-15).

A call is a folder under `projects/<path>/sessions/`, and moving it is one
`os.replace` of that folder, never a copy-then-delete: a copy that fails
halfway leaves two partial calls, and a delete after a bad copy loses one.

What makes it safe is what it refuses, each with a sentence the operator can
act on:

- a call still recording, or one whose stop did not finish (`closed_at`
  missing): its folder may still be written to, or its tail is suspect;
- a call something was already derived from in its project: extracted
  claims, review logs, a knowledge-base copy, a pre-registration boundary.
  Those rows are keyed by the session id in the SOURCE project's files, and
  would be left behind naming a call that is no longer there. The check is
  `forget.plan`'s own, so "derived from" means exactly what erasing means;
- a file that could not be checked, a clash with a call of the same id at
  the target, an unknown target, the same project;
- a folder Windows will not rename (another program has it open) or a
  target on another drive.

Logs name the session id and the two project paths, never content.
"""

from __future__ import annotations

import errno
import logging
import os
from pathlib import Path
from typing import Optional

from app import projects as projects_mod
from app.session import forget as forget_mod
from app.session import reader as session_reader

logger = logging.getLogger(__name__)


class MoveRefused(Exception):
    """A move that was not made. The message is shown to the operator as is."""


def _source_project(session_dir: Path, repo_root: Optional[Path]) -> "projects_mod.ProjectPaths":
    projects_root = (repo_root or projects_mod.REPO_ROOT) / projects_mod.PROJECTS_DIR_NAME
    try:
        relative = session_dir.resolve().parent.parent.relative_to(projects_root.resolve())
        if session_dir.parent.name != projects_mod.SESSIONS_DIR_NAME:
            raise ValueError("not under sessions/")
        return projects_mod.resolve(relative.as_posix(), repo_root=repo_root)
    except (ValueError, projects_mod.ProjectPathError) as exc:
        raise MoveRefused("That folder is not a recorded call in a project.") from exc


def _target_project(to_project: str, repo_root: Optional[Path]) -> "projects_mod.ProjectPaths":
    try:
        target = projects_mod.resolve(to_project, repo_root=repo_root)
    except projects_mod.ProjectPathError as exc:
        raise MoveRefused(f"There is no project called {to_project}.") from exc
    if not target.node_dir.is_dir():
        raise MoveRefused(f"There is no project called {to_project}.")
    return target


def _check_nothing_derived(session_id: str, source: "projects_mod.ProjectPaths") -> None:
    node = forget_mod.Node(source.path, source.sessions_root, source.context_dir,
                           source.node_dir / projects_mod.KNOWLEDGE_DIR_NAME)
    plan = forget_mod.plan(session_id, node)
    if plan.unreadable:
        raise MoveRefused(
            f"Could not check whether this call was already reviewed in {source.path} "
            "(a file there does not parse), so it was not moved.")
    if plan.rows or plan.kb_doc_ids or plan.digest_entries or plan.registered_after:
        raise MoveRefused(
            f"This call was already reviewed in {source.path}; moving it would leave its findings behind.")


def move_call(session_dir: Path, to_project: str, *, repo_root: Optional[Path] = None) -> Path:
    """Moves the call in `session_dir` into `to_project`'s sessions folder and
    returns its new folder. Raises `MoveRefused` and leaves everything as it
    was when it cannot."""
    session_dir = Path(session_dir)
    source = _source_project(session_dir, repo_root)
    session_id = session_dir.name
    if session_id not in session_reader.list_session_ids(source.sessions_root):
        raise MoveRefused("That folder is not a recorded call in a project.")
    target = _target_project(to_project, repo_root)
    if target.path == source.path:
        raise MoveRefused(f"This call is already filed under {source.path}.")
    if not session_reader.read_session(session_dir).closed:
        raise MoveRefused("This call is still recording or did not close cleanly, so it was not moved.")
    _check_nothing_derived(session_id, source)

    destination = target.sessions_root / session_id
    if destination.exists():
        raise MoveRefused(f"{target.path} already has a call with this id, so it was not moved.")
    target.sessions_root.mkdir(parents=True, exist_ok=True)
    try:
        os.replace(session_dir, destination)
    except PermissionError as exc:
        raise MoveRefused(
            "The call's folder is open in another program (a transcript view or the hub?). "
            "Close it and try again.") from exc
    except OSError as exc:
        if exc.errno == errno.EXDEV:
            raise MoveRefused("That project is on a different drive, so the call was not moved.") from exc
        raise MoveRefused(f"The call could not be moved ({type(exc).__name__}).") from exc
    logger.info("call moved session_id=%s from=%s to=%s", session_id, source.path, target.path)
    return destination
