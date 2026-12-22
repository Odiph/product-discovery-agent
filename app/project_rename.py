"""Renaming a project: `python -m app rename-project` (2026-12-22).

A project's folder name is its identity, and copies of it live in other files:
each call's `session.json`, the origin of a document indexed from inside the
project (whose id is derived from that path), the coach digest's reference to
that id, and the picker's memory. A rename changes them together or not at all.

Names pasted anywhere else (a script, a debrief message, another repository's
`.discovery-copilot.json`) cannot be found from here. So the project remembers
what it was called (`app/project_names.py`), and `current_path` sends an old
name to its present one. Without that,
`start --project <old name>` would quietly begin a second, empty project.

A note (`.rename-in-progress.json`) is on disk while the change is made. If the
computer stops halfway, the next `rename-project` finds it and finishes the job:
every step can be repeated.

What people said is never edited: transcripts, briefs, claims and logs keep
the name that was true at the time, and so does a call's list of what its coach
was grounded in (`grounding_sources`). Logs name project paths, never content.
"""

from __future__ import annotations

import dataclasses
import json
import logging
import os
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Mapping, Optional

from app import project_meta
from app import projects as projects_mod
from app.kb.digest import DIGEST_FILENAME
from app.kb.store import DOCUMENTS_DIR_NAME, KnowledgeStore
from app.overlay.new_project import slugify
from app.overlay.picker_model import LABEL_KEY
from app.overlay.picker_prefs import PREFS_FILENAME
from app.project_names import FORMERLY_KEY, former_names, formerly, renamed

logger = logging.getLogger(__name__)

SESSION_FILENAME = "session.json"
# An unclosed call this fresh may still be recording. An older one is a call
# that crashed, and must not block a rename for ever.
LIVE_CALL_WINDOW_S = 3600
JOURNAL_FILENAME = ".rename-in-progress.json"
UNFINISHED = ("The rename is only half done. No call was deleted. Close the app and any program with the "
              "project's files open, then run rename-project again to finish it; do not move files by hand.")


class RenameRefused(Exception):
    """A rename that was not made. The message is shown to the operator as is."""


@dataclass(frozen=True)
class RenamePlan:
    old: str
    new: str
    label: str
    old_dir: Path
    new_dir: Path
    calls: int
    documents: int
    writes: "Mapping[Path, bytes]"
    """The new content of each changed file, by its path AFTER the move.
    `project.json` comes first: with it on disk, the old name works."""
    removes: "tuple[Path, ...]"
    journal: Path
    already_moved: bool = False

    @property
    def moves(self) -> bool:
        return self.old != self.new


@dataclass(frozen=True)
class _Move:
    """Where the project's files are now, and where they end up."""
    old: str
    new: str
    here: Path
    old_dir: Path
    new_dir: Path

    def after(self, path: Path) -> Path:
        return self.new_dir / path.relative_to(self.here) if path.is_relative_to(self.here) else path

    def origin(self, origin: str) -> str:
        """A document's origin inside the project follows it, compared the way
        the file system compares. Any other origin is unchanged."""
        before, after = (str(d.parent.resolve() / d.name) for d in (self.old_dir, self.new_dir))
        head, rest = origin[:len(before)], origin[len(before):]
        same = os.path.normcase(head) == os.path.normcase(before)
        return after + rest if same and (not rest or rest[0] in "\\/#") else origin


def _json_bytes(data: object, indent: int = 2) -> bytes:
    return json.dumps(data, ensure_ascii=False, indent=indent).encode("utf-8")


def _read_object(path: Path) -> dict:
    try:
        data = json.loads(path.read_bytes().decode("utf-8"))
    except (OSError, ValueError) as exc:
        raise RenameRefused(f"{path} could not be read ({type(exc).__name__}).") from exc
    if not isinstance(data, dict):
        raise RenameRefused(f"{path} is not in the expected form.")
    return data


def _refuse_if_recording(session_dir: Path, record: dict) -> None:
    if "closed_at" in record:
        return
    # `session.json` is written when a call starts, and again by a rename, so it
    # only counts while the call has nothing else yet.
    files = list(session_dir.iterdir())
    recorded = [child for child in files if child.name != SESSION_FILENAME] or files
    newest = max(child.stat().st_mtime for child in recorded)
    if time.time() - newest < LIVE_CALL_WINDOW_S:
        raise RenameRefused("A call in this project may still be recording. Stop it first, then rename.")


def _session_writes(move: _Move) -> "tuple[int, dict[Path, bytes]]":
    calls, writes = 0, {}
    for path in sorted(move.here.rglob(f"{projects_mod.SESSIONS_DIR_NAME}/*/{SESSION_FILENAME}")):
        calls += 1
        data = _read_object(path)
        _refuse_if_recording(path.parent, data)
        name = data.get("project")
        if not isinstance(name, str) or renamed(name, move.old, move.new) == name:
            continue
        # One value is replaced in the text, so the rest of the record stays
        # byte for byte what the recording wrote.
        target = renamed(name, move.old, move.new)
        pattern = r'("project"\s*:\s*)' + re.escape(json.dumps(name))
        changed = re.sub(pattern, lambda m: m.group(1) + json.dumps(target), path.read_bytes().decode("utf-8"))
        if json.loads(changed) != {**data, "project": target}:
            raise RenameRefused(f"{path} could not be updated safely.")
        writes[move.after(path)] = changed.encode("utf-8")
    return calls, writes


def _document_writes(move: _Move, root: Path) -> "tuple[int, dict[Path, bytes], list[Path]]":
    """Every project's knowledge base is read: a parent may have indexed a
    file that lives in the renamed child."""
    count, writes, removes = 0, {}, []
    nodes = (root / projects_mod.PROJECTS_DIR_NAME / n.path for n in projects_mod.list_projects(repo_root=root))
    for knowledge in (node / projects_mod.KNOWLEDGE_DIR_NAME for node in nodes):
        stored, damaged = KnowledgeStore(knowledge).scan()
        if damaged and knowledge.is_relative_to(move.here):
            raise RenameRefused(f"{damaged[0]} in the knowledge base is damaged.")
        ids = {}
        for item in stored:
            document = dataclasses.replace(item.document, origin=move.origin(item.document.origin))
            if document.origin == item.document.origin:
                continue
            folder = move.after(knowledge) / DOCUMENTS_DIR_NAME
            writes[folder / f"{document.doc_id}.json"] = _json_bytes(document.to_record(), indent=1)
            removes.append(folder / f"{item.doc_id}.json")
            ids[item.doc_id] = document.doc_id
            count += 1
        digest = knowledge / DIGEST_FILENAME
        if ids and digest.is_file():
            text = digest.read_bytes().decode("utf-8")
            for before, after in ids.items():
                text = text.replace(json.dumps(before), json.dumps(after))
            writes[move.after(digest)] = text.encode("utf-8")
    return count, writes, removes


def _prefs_write(repo_root: Path, old: str, new: str) -> "dict[Path, bytes]":
    path = repo_root / PREFS_FILENAME
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}  # a convenience file: absent or damaged never blocks a rename
    if not isinstance(data, dict):
        return {}
    last, types = data.get("last"), data.get("call_type")
    changed = {
        **data,
        **({"last": renamed(last, old, new)} if isinstance(last, str) else {}),
        **({"call_type": {renamed(k, old, new): v for k, v in types.items()}} if isinstance(types, dict) else {}),
    }
    return {} if changed == data else {path: _json_bytes(changed)}


def _meta_write(move: _Move, label: str) -> "dict[Path, bytes]":
    path = move.here / project_meta.PROJECT_META_FILENAME
    data = _read_object(path) if path.exists() else {}
    known = (*formerly(move.here), *([move.old] if move.old != move.new else []))
    names = [name for name in dict.fromkeys(known) if name != move.new]
    kept = {key: value for key, value in data.items() if key != FORMERLY_KEY}
    return {move.after(path): _json_bytes({**kept, LABEL_KEY: label, **({FORMERLY_KEY: names} if names else {})})}


def _journal_path(root: Path) -> Path:
    return root / projects_mod.PROJECTS_DIR_NAME / JOURNAL_FILENAME


def _build(move: _Move, label: str, root: Path) -> RenamePlan:
    calls, sessions = _session_writes(move)
    count, documents, removes = _document_writes(move, root) if move.old != move.new else (0, {}, [])
    return RenamePlan(
        old=move.old, new=move.new, label=label, old_dir=move.old_dir, new_dir=move.new_dir,
        calls=calls, documents=count, removes=tuple(removes), journal=_journal_path(root),
        writes={**_meta_write(move, label), **sessions, **documents, **_prefs_write(root, move.old, move.new)},
        already_moved=move.here == move.new_dir)


def plan_rename(project: str, name: str, *, folder: "Optional[str]" = None,
                repo_root: "Optional[Path]" = None) -> RenamePlan:
    """Everything the rename would change. Reads only; raises `RenameRefused`."""
    root = repo_root or projects_mod.REPO_ROOT
    if interrupted(repo_root=root) is not None:
        raise RenameRefused("An earlier rename was interrupted and has to be finished first.")
    label = " ".join(name.split())
    if not label:
        raise RenameRefused("Give the project's new name.")
    source = _existing(project, root)
    target = _target(source, folder if folder is not None else slugify(label), root)
    _refuse_a_shown_name(source, label, root)
    try:
        return _build(_Move(source.path, target.path, source.node_dir, source.node_dir, target.node_dir), label, root)
    except RenameRefused as exc:
        raise RenameRefused(f"{exc} Nothing was renamed.") from exc
    except OSError as exc:
        raise RenameRefused(f"A file could not be read ({type(exc).__name__}: {exc.filename}). "
                            "Nothing was renamed.") from exc


def same_name(one: str, other: str) -> bool:
    """Whether two names read the same: case, spaces and punctuation aside. Not
    `slugify`, which drops every letter that is not Latin."""
    def letters(name: str) -> str:
        return "".join(c for c in name.casefold() if c.isalnum())

    return one.casefold() == other.casefold() or letters(one) == letters(other) != ""


def _refuse_a_shown_name(source: "projects_mod.ProjectPaths", label: str, root: Path) -> None:
    """Two rows with one name next to each other in the picker, and a call is
    filed under the wrong customer."""
    parent = source.path.split("/")[:-1]
    for node in projects_mod.list_projects(repo_root=root):
        if node.path == source.path or node.path.split("/")[:-1] != parent:
            continue
        meta = root / projects_mod.PROJECTS_DIR_NAME / node.path / project_meta.PROJECT_META_FILENAME
        try:
            shown = json.loads(meta.read_text(encoding="utf-8")).get(LABEL_KEY)
        except (OSError, ValueError, AttributeError):
            shown = None
        names = [node.label, *([shown] if isinstance(shown, str) else [])]
        if any(same_name(n, label) for n in names):
            raise RenameRefused(f"There is already a project called {label} ({node.path}).")


def _target(source: "projects_mod.ProjectPaths", slug: str, root: Path) -> "projects_mod.ProjectPaths":
    if not slug:
        raise RenameRefused("That name has no letters a folder can use. Add --folder with a short "
                            "Latin name, for example --folder acme.")
    if slug.lower() in projects_mod.NON_NODE_DIR_NAMES or slug.startswith("_"):
        raise RenameRefused(f"The app uses a folder called {slug} for itself. Add --folder with another "
                            "name; the project is still shown under the name you gave.")
    try:
        if "/" in slug:
            raise projects_mod.ProjectPathError("the folder is one name, without '/'")
        target = projects_mod.resolve("/".join((*source.path.split("/")[:-1], slug)), repo_root=root)
    except projects_mod.ProjectPathError as exc:
        raise RenameRefused(f"That folder name cannot be used: {exc}") from exc
    if target.node_dir.exists():
        if target.node_dir.samefile(source.node_dir):
            return source  # the same folder, perhaps in another case: only the shown name changes
        raise RenameRefused(f"There is already a project called {target.path}. Two projects are never merged.")
    for old, now in former_names(repo_root=root):
        if renamed(old, target.path, "") != old and renamed(now, source.path, "") == now:
            raise RenameRefused(f"{old} is the former name of {now}, so old links to it would break.")
    return target


def interrupted(*, repo_root: "Optional[Path]" = None) -> "Optional[RenamePlan]":
    """The plan that finishes a rename the computer never completed, or `None`.
    A note whose move never happened is ignored: nothing was changed yet, and
    the next rename writes its own."""
    root = repo_root or projects_mod.REPO_ROOT
    journal = _journal_path(root)
    if not journal.exists():
        return None
    try:
        data = json.loads(journal.read_text(encoding="utf-8"))
        old, new = (projects_mod.resolve(data[key], repo_root=root) for key in ("old", "new"))
        label = str(data["label"])
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise RenameRefused(f"The note an interrupted rename left cannot be read ({journal}). Check that the "
                            "project's folder has the name you expect, then delete that file and try again.") from exc
    if old.path != new.path and old.node_dir.exists() and new.node_dir.exists():
        raise RenameRefused(f"An interrupted rename left both {old.path} and {new.path}. Compare the two "
                            f"folders by hand, then delete {journal}.")
    if old.node_dir.exists():
        return None
    if not new.node_dir.exists():
        raise RenameRefused(f"An interrupted rename left neither {old.path} nor {new.path}. "
                            f"Look for the folder by hand, then delete {journal}.")
    try:
        return _build(_Move(old.path, new.path, new.node_dir, old.node_dir, new.node_dir), label, root)
    except (RenameRefused, OSError) as exc:
        raise RenameRefused(f"{UNFINISHED} What stopped it: {exc}") from exc


def _existing(project: str, root: Path) -> "projects_mod.ProjectPaths":
    try:
        source = projects_mod.resolve(project, repo_root=root)
    except projects_mod.ProjectPathError as exc:
        raise RenameRefused(str(exc)) from exc
    if not source.node_dir.is_dir():
        raise RenameRefused(f"There is no project called {project}.")
    if project_meta.is_unfiled(source.path):
        raise RenameRefused("Unfiled is where calls without a project go; it cannot be renamed.")
    # Only a listed project: `acme/sessions` is a folder too, and moving it would
    # take acme's calls away. The listed path also has the case that is on disk;
    # Windows and macOS find `ACME` when the folder is `acme`.
    for node in projects_mod.list_projects(repo_root=root):
        listed = projects_mod.resolve(node.path, repo_root=root)
        if listed.node_dir.samefile(source.node_dir):
            return listed
    raise RenameRefused(f"There is no project called {project}.")


def _write(path: Path, content: bytes) -> None:
    temp = path.with_name(path.name + ".tmp")
    with temp.open("wb") as file:
        file.write(content)
        file.flush()
        os.fsync(file.fileno())  # the note must survive losing power
    os.replace(temp, path)


def apply_rename(plan: RenamePlan, *, write: "Callable[[Path, bytes], None]" = _write) -> None:
    """Makes the change, or puts everything back and raises. Being stopped
    (Ctrl+C) puts everything back too; losing power leaves the note."""
    before: "dict[Path, Optional[tuple[bytes, int]]]" = {}
    moved = False
    try:
        _write(plan.journal, _json_bytes({"old": plan.old, "new": plan.new, "label": plan.label}))
        if plan.moves and not plan.already_moved:
            os.rename(plan.old_dir, plan.new_dir)
            moved = True
        for path in (*plan.writes, *plan.removes):
            before[path] = (path.read_bytes(), path.stat().st_mtime_ns) if path.exists() else None
        for path, content in plan.writes.items():
            write(path, content)
            if path.name == SESSION_FILENAME and before[path] is not None:
                _set_time(path, before[path][1])  # its time says when the call was
        for path in plan.removes:
            path.unlink(missing_ok=True)
    except BaseException as exc:
        # Moved but stopped before `moved` was set: the folders say so.
        _undo(plan, before, moved or (plan.moves and not plan.already_moved and not plan.old_dir.exists()))
        if isinstance(exc, OSError) and plan.already_moved:
            raise RenameRefused(UNFINISHED) from exc
        if isinstance(exc, OSError):
            raise RenameRefused(f"The project's folder or a file in it could not be changed ({type(exc).__name__}). "
                                "Close the app and any program with those files open, then try again. "
                                "Everything was put back; nothing was renamed.") from exc
        raise
    plan.journal.unlink()
    logger.info("project renamed from=%s to=%s files=%d", plan.old, plan.new, len(plan.writes))


def _set_time(path: Path, mtime_ns: int) -> None:
    os.utime(path, ns=(mtime_ns, mtime_ns))


def _undo(plan: RenamePlan, before: "Mapping[Path, Optional[tuple[bytes, int]]]", moved: bool) -> None:
    failed = []
    for path, was in before.items():
        try:
            path.with_name(path.name + ".tmp").unlink(missing_ok=True)
            if was is None:
                path.unlink(missing_ok=True)
            elif not path.exists() or path.read_bytes() != was[0]:
                _write(path, was[0])
                _set_time(path, was[1])
        except OSError as exc:
            logger.error("undoing a rename failed error_type=%s", type(exc).__name__)
            failed.append(path)
    if moved and not failed:
        try:
            os.rename(plan.new_dir, plan.old_dir)
        except OSError as exc:
            logger.error("moving a project back failed error_type=%s", type(exc).__name__)
            failed.append(plan.new_dir)
    if failed:
        # The note stays, so the next run can finish what this one started.
        raise RenameRefused(UNFINISHED)
    if not plan.already_moved:
        plan.journal.unlink(missing_ok=True)
