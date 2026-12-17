"""The rows of the overlay's NEW CALL picker, and how each row reads.

Pure and headless: it looks at the project tree on disk and returns frozen
rows, so the rules (what is hidden, what a row is called, what order the rows
come in) are tested without a Tk window.

**What is hidden, and why.** The picker used to list every folder under
`projects/`: test buckets (`_eval`), `__pycache__`, empty folders and eight
demo nodes. A row the operator cannot use is a row they have to read past on
every call. So a row is shown only when it can hold a call (it has a
`project.json`, a `context/` or a `sessions/`), or when something under it
can (then it is a group header). Demos are one link away, never gone.

**A broken `project.json` never costs a row.** The label is read defensively:
any failure falls back to the folder name, prettified. A project the operator
has on disk must not vanish from the picker because one file in it is bad.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Optional

from app import project_meta
from app import projects as projects_mod

SESSION_STAMP_FORMAT = "%Y%m%dT%H%M%S"
LABEL_KEY = "label"
DAYS_SHOWN_AS_AGO = 6


@dataclass(frozen=True)
class PickerRow:
    path: str
    label: str
    depth: int
    calls: int
    last_call: Optional[datetime]
    is_group: bool
    demo: bool


def prettify(segment: str) -> str:
    """`shmuber-eats_demo` -> `Shmuber eats demo`."""
    words = segment.replace("_", " ").replace("-", " ").split()
    text = " ".join(words).lower()
    return text[:1].upper() + text[1:]


def relative_when(when: datetime, now: datetime) -> str:
    days = (now.date() - when.date()).days
    if days <= 0:
        return "today"
    if days == 1:
        return "yesterday"
    if days <= DAYS_SHOWN_AS_AGO:
        return f"{days} days ago"
    return when.strftime("%d %b")


def row_detail(row: PickerRow, now: datetime) -> str:
    if row.calls == 0:
        return ""
    count = "1 call" if row.calls == 1 else f"{row.calls} calls"
    if row.last_call is None:
        return count
    return f"{count} · {relative_when(row.last_call, now)}"


def _declared_label(node_dir: Path) -> Optional[str]:
    try:
        data = json.loads((node_dir / project_meta.PROJECT_META_FILENAME).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    value = data.get(LABEL_KEY) if isinstance(data, dict) else None
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _calls(sessions_root: Path) -> "tuple[int, Optional[datetime]]":
    try:
        names = [child.name for child in sessions_root.iterdir() if child.is_dir()]
    except OSError:
        return 0, None
    stamps = []
    for name in names:
        try:
            stamps.append(datetime.strptime(name, SESSION_STAMP_FORMAT))
        except ValueError:
            continue
    return len(names), (max(stamps) if stamps else None)


def _is_junk(path: str) -> bool:
    segments = path.split("/")
    for index, segment in enumerate(segments):
        if not segment.startswith("_"):
            continue
        if index == 0 and segment == project_meta.UNFILED_PROJECT:
            continue
        return True
    return False


@dataclass(frozen=True)
class _Node:
    path: str
    depth: int
    node_dir: Path
    can_hold_call: bool
    holds_files: bool
    demo: bool


def _nodes(show_demos: bool, repo_root: Optional[Path]) -> "list[_Node]":
    listed = project_meta.for_picker(projects_mod.list_projects(repo_root=repo_root), repo_root=repo_root)
    demo_prefixes: "list[str]" = []
    kept: "list[_Node]" = []
    for node in listed:
        if _is_junk(node.path):
            continue
        node_dir = projects_mod.resolve(node.path, repo_root=repo_root).node_dir
        inherited_demo = any(node.path.startswith(prefix + "/") for prefix in demo_prefixes)
        demo = inherited_demo or project_meta.is_demo_node(node_dir)
        if demo and not inherited_demo:
            demo_prefixes.append(node.path)
        if demo and not show_demos:
            continue
        has_meta = (node_dir / project_meta.PROJECT_META_FILENAME).is_file()
        kept.append(_Node(
            path=node.path,
            depth=node.depth,
            node_dir=node_dir,
            # The unfiled bucket is the fallback for a call with no project: always offered.
            can_hold_call=(has_meta or node.has_context or node.has_sessions
                           or project_meta.is_unfiled(node.path)),
            holds_files=node.has_context or node.has_sessions,
            demo=demo,
        ))
    return kept


def _parent(path: str) -> str:
    return path.rpartition("/")[0]


def build_rows(*, show_demos: bool, repo_root: Optional[Path] = None) -> "tuple[PickerRow, ...]":
    nodes = _nodes(show_demos, repo_root)
    paths = {node.path for node in nodes}

    # A node is visible when it can hold a call or a visible node sits under it.
    visible: "set[str]" = set()
    for node in reversed(nodes):  # children come after parents in list order
        has_visible_child = any(_parent(other) == node.path for other in visible)
        if node.can_hold_call or has_visible_child:
            visible.add(node.path)

    rows: "dict[str, PickerRow]" = {}
    for node in nodes:
        if node.path not in visible:
            continue
        has_visible_child = any(_parent(other) == node.path for other in visible)
        calls, last_call = _calls(projects_mod.resolve(node.path, repo_root=repo_root).sessions_root)
        rows[node.path] = PickerRow(
            path=node.path,
            label=_declared_label(node.node_dir) or prettify(node.path.rsplit("/", 1)[-1]),
            depth=node.depth,
            calls=calls,
            last_call=last_call,
            is_group=has_visible_child and not node.holds_files,
            demo=node.demo,
        )

    children: "dict[str, list[str]]" = {}
    for path in rows:
        parent = _parent(path)
        key = parent if parent in paths and parent in rows else ""
        children.setdefault(key, []).append(path)

    def newest(path: str) -> Optional[datetime]:
        own = rows[path].last_call
        below = [newest(child) for child in children.get(path, [])]
        stamps = [stamp for stamp in [own, *below] if stamp is not None]
        return max(stamps) if stamps else None

    def sort_key(path: str) -> "tuple[int, int, float, str]":
        stamp = newest(path)
        unfiled = 1 if project_meta.is_unfiled(path) else 0
        never = 1 if stamp is None else 0
        return (unfiled, never, -(stamp.timestamp()) if stamp else 0.0, rows[path].label.casefold())

    ordered: "list[PickerRow]" = []

    def emit(parent: str) -> None:
        for path in sorted(children.get(parent, []), key=sort_key):
            ordered.append(rows[path])
            emit(path)

    emit("")
    return tuple(ordered)
