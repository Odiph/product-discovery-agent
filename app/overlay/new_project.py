"""Creating a project from the overlay's "+ New project" form.

Until now a project could only be made with `author --project <name>`. The
form asks for a name and, optionally, what the operator wants to learn; this
module turns that into `projects/<slug>/` with a `project.json` carrying the
typed name as its `label`, and an empty `context/`.

**A duplicate is refused, never merged into.** "Lunch Box" and an existing
`lunch-box/` are the same folder on disk, and so is a project whose label
slugifies to the same thing. Writing a `project.json` into someone's existing
folder would silently rename it, so both are refused before anything is
written.
"""

from __future__ import annotations

import json
import os
import re
import shutil
from pathlib import Path
from typing import Optional

from app import project_meta, project_names
from app import projects as projects_mod
from app.coach import ost
from app.overlay.picker_model import LABEL_KEY

MAX_SLUG_CHARS = 40

ERROR_BLANK = "Give the project a name"
ERROR_NO_LETTERS = "Use letters or numbers in the name"
ERROR_DUPLICATE = "A project with that name already exists"
ERROR_RESERVED = "That name is reserved"
ERROR_FORMER = "That is another project's old name"

_NOT_SLUG = re.compile(r"[^a-z0-9]+")


def slugify(name: str) -> str:
    """`"Lunch Box!"` -> `"lunch-box"`."""
    slug = _NOT_SLUG.sub("-", name.strip().lower()).strip("-")
    return slug[:MAX_SLUG_CHARS].strip("-")


def _projects_dir(repo_root: Optional[Path]) -> Path:
    return (repo_root or projects_mod.REPO_ROOT) / projects_mod.PROJECTS_DIR_NAME


def _existing_slugs(repo_root: Optional[Path]) -> "set[str]":
    root = _projects_dir(repo_root)
    try:
        children = [child for child in root.iterdir() if child.is_dir()]
    except OSError:
        return set()
    taken = {os.path.normcase(child.name) for child in children}
    for child in children:
        try:
            data = json.loads((child / project_meta.PROJECT_META_FILENAME).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        label = data.get(LABEL_KEY) if isinstance(data, dict) else None
        if isinstance(label, str) and slugify(label):
            taken.add(os.path.normcase(slugify(label)))
    return taken


def validate_name(name: str, *, repo_root: Optional[Path] = None) -> Optional[str]:
    """The error to show under the Name field, or None when the name is fine."""
    if not name.strip():
        return ERROR_BLANK
    slug = slugify(name)
    if not slug:
        return ERROR_NO_LETTERS
    try:
        projects_mod.normalize(slug)
    except projects_mod.ProjectPathError:
        return ERROR_RESERVED
    if slug.startswith("_") or slug in projects_mod.NON_NODE_DIR_NAMES:
        return ERROR_RESERVED
    if os.path.normcase(slug) in _existing_slugs(repo_root):
        return ERROR_DUPLICATE
    # Links to a renamed project still use its old name; a new project under
    # it would hand them another customer's calls.
    old_names = {os.path.normcase(old.split("/")[0]) for old, now in project_names.former_names(repo_root=repo_root)
                 if os.path.normcase(old.split("/")[0]) != os.path.normcase(now.split("/")[0])}
    if os.path.normcase(slug) in old_names:
        return ERROR_FORMER
    return None


def create_project(name: str, outcome: str = "", *, repo_root: Optional[Path] = None) -> str:
    """Creates the project and returns its path. Raises `ValueError` with the
    text to show when the name or the outcome is refused; nothing is written
    in that case."""
    error = validate_name(name, repo_root=repo_root)
    if error is not None:
        raise ValueError(error)
    outcome_payload = None
    if outcome.strip():
        outcome_payload, outcome_error = ost.validate_outcome_payload({ost.OUTCOME_KEY: outcome})
        if outcome_error is not None:
            raise ValueError(outcome_error)

    slug = slugify(name)
    paths = projects_mod.resolve(slug, repo_root=repo_root)
    paths.node_dir.parent.mkdir(parents=True, exist_ok=True)
    paths.node_dir.mkdir()  # raises FileExistsError if a race made it meanwhile
    try:
        meta = {LABEL_KEY: name.strip(), project_meta.CORPUS_KEY: project_meta.CORPUS_REAL}
        (paths.node_dir / project_meta.PROJECT_META_FILENAME).write_text(
            json.dumps(meta, indent=2), encoding="utf-8"
        )
        paths.context_dir.mkdir()
        if outcome_payload is not None:
            (paths.context_dir / ost.OUTCOME_FILENAME).write_text(
                json.dumps(outcome_payload, indent=2), encoding="utf-8"
            )
    except OSError:
        shutil.rmtree(paths.node_dir, ignore_errors=True)
        raise
    return paths.path
