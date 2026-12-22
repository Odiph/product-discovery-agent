"""The names a project used to have, and where they lead now.

`rename-project` records each old path under `formerly` in the project's
`project.json`. Every command line and the MCP server ask `current_path`
before using a project's name, so an old one in a script, a saved debrief
message or another repository's link still reaches the project.

**An old name must never lead into another customer's project.** A folder that
exists is always itself, and once a name (or the start of it) is in use again,
old names under it stop leading to a different project. New projects are
refused a former name (`app/overlay/new_project.py`), so that is a second lock.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Optional

from app import project_meta
from app import projects as projects_mod

FORMERLY_KEY = "formerly"


def _folded(path: str) -> "tuple[str, ...]":
    """Segments compared as the file system compares them (Windows: any case)."""
    return tuple(os.path.normcase(segment) for segment in path.split("/"))


def renamed(path: str, old: str, new: str) -> str:
    """`path` with a leading `old` replaced, on whole segments only: `acme`
    never touches `acme-corp`."""
    size = len(_folded(old))
    if _folded(path)[:size] != _folded(old):
        return path
    return "/".join((new, *path.split("/")[size:]))


def formerly(node_dir: Path) -> "tuple[str, ...]":
    try:
        data = json.loads((node_dir / project_meta.PROJECT_META_FILENAME).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ()
    names = data.get(FORMERLY_KEY) if isinstance(data, dict) else None
    return tuple(n for n in names if isinstance(n, str) and n) if isinstance(names, list) else ()


def former_names(*, repo_root: "Optional[Path]" = None) -> "tuple[tuple[str, str], ...]":
    """Every (old path, present path) recorded in the tree."""
    root = (repo_root or projects_mod.REPO_ROOT) / projects_mod.PROJECTS_DIR_NAME
    return tuple((old, node.path) for node in projects_mod.list_projects(repo_root=repo_root)
                 for old in formerly(root / node.path))


def _existing_depth(path: str, root: Path) -> int:
    """How many leading segments of `path` are folders on disk."""
    segments = path.split("/")
    return next((size for size in range(len(segments), 0, -1) if root.joinpath(*segments[:size]).is_dir()), 0)


def _step(path: str, names: "tuple[tuple[str, str], ...]", root: Path) -> "Optional[str]":
    depth = _existing_depth(path, root)
    matches = {
        (len(_folded(old)), renamed(path, old, new)) for old, new in names
        if _folded(path)[:len(_folded(old))] == _folded(old) and len(_folded(old)) > depth
        and (depth == 0 or _folded(new)[0] == _folded(path)[0])
    }
    longest = max((size for size, _ in matches), default=0)
    targets = {target for size, target in matches if size == longest}
    return targets.pop() if len(targets) == 1 else None


def current_path(path: str, *, repo_root: "Optional[Path]" = None) -> str:
    """The present name of a project named by an old one, through any number of
    renames. A name that exists on disk is always itself; an unknown, ambiguous
    or malformed one comes back unchanged, for the caller's own check."""
    root = (repo_root or projects_mod.REPO_ROOT) / projects_mod.PROJECTS_DIR_NAME
    try:
        now = projects_mod.resolve(path, repo_root=repo_root).path
        if root.joinpath(now).is_dir():
            return path
        names = former_names(repo_root=repo_root)
        seen = {now}
        while (following := _step(now, names, root)) is not None:
            if following in seen:
                return path
            now = following
            seen.add(now)
            if root.joinpath(now).is_dir():
                break
        return now if len(seen) > 1 else path
    except (projects_mod.ProjectPathError, OSError):
        return path
