"""What the NEW CALL picker remembers: the last project used, and each
project's call type (Interview or Just transcript).

Same contract as `coach_memory.CoachMemory`: a small git-ignored JSON file at
the repo root, written atomically. Anything wrong with it -- absent, damaged,
a value that is not known, unwritable -- falls back to the defaults and never
stops the overlay: this is a convenience, not a record.
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Dict, Optional, Sequence

from app import project_meta
from app.overlay.picker_model import PickerRow

logger = logging.getLogger(__name__)

PREFS_FILENAME = ".overlay-picker.json"
CALL_INTERVIEW = "interview"
CALL_TRANSCRIPT = "transcript"
CALL_TYPES = (CALL_INTERVIEW, CALL_TRANSCRIPT)


class PickerPrefs:
    def __init__(self, path: Path) -> None:
        self._path = Path(path)
        self._last, self._types = self._read()
        self._captions = self._read_captions()

    def _load(self) -> "dict":
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def _read_captions(self) -> "Dict[str, bool]":
        raw = self._load().get("captions_folded")
        if not isinstance(raw, dict):
            return {}
        return {kind: value for kind, value in raw.items()
                if isinstance(kind, str) and isinstance(value, bool)}

    def captions_folded(self, kind: str) -> bool:
        """Whether the live panel's captions are folded for this body kind
        (UX redesign phase 2). Defaults: a scripted call shows them, a
        general-coach call starts folded (the coach leads there)."""
        return self._captions.get(kind, kind == "general")

    def remember_captions(self, kind: str, folded: bool) -> None:
        self._captions = {**self._captions, kind: bool(folded)}
        self._save()

    def _read(self) -> "tuple[Optional[str], Dict[str, str]]":
        data = self._load()
        if not data:
            return None, {}
        last = data.get("last")
        raw_types = data.get("call_type")
        types = {
            project: kind
            for project, kind in (raw_types.items() if isinstance(raw_types, dict) else ())
            if isinstance(project, str) and kind in CALL_TYPES
        }
        return (last if isinstance(last, str) and last else None), types

    def last_project(self) -> Optional[str]:
        return self._last

    def call_type(self, project: str) -> str:
        return self._types.get(project, CALL_INTERVIEW)

    def remember(self, project: str, call_type: str) -> None:
        self._last = project
        if call_type in CALL_TYPES:
            self._types = {**self._types, project: call_type}
        self._save()

    def _save(self) -> None:
        payload = {"last": self._last, "call_type": self._types, "captions_folded": self._captions}
        temp = self._path.with_name(self._path.name + ".tmp")
        try:
            temp.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
            os.replace(temp, self._path)
        except OSError as exc:
            logger.warning("could not save the picker choice error_type=%s", type(exc).__name__)
            try:
                temp.unlink()
            except OSError:
                pass


def default_selection(rows: Sequence[PickerRow], last: Optional[str]) -> Optional[str]:
    """`last` if it is still a selectable row, else the most recent real project,
    else the unfiled bucket, else nothing."""
    selectable = [row.path for row in rows if not row.is_group]
    if last in selectable:
        return last
    for path in selectable:
        if not project_meta.is_unfiled(path):
            return path
    return selectable[0] if selectable else None
