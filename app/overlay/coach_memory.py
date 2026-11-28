"""How the coach was last left, so the next recording starts the same way.

One mode per KIND of recording, because they cost differently: an unfiled
recording has only a general coach and starts OFF (free until asked for), a
project starts ON, as it always has. The overlay writes the mode the interview
REPORTED (its `[coach-state]` line), never the one clicked, so a change the
interview refused is not remembered.

A small JSON file at the repo root, git-ignored. Anything wrong with it -- not
there, damaged, a value that is not a mode, unwritable -- falls back to the
defaults and never stops the overlay: this is a convenience.
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Dict

from app.control import COACH_MODES

logger = logging.getLogger(__name__)

SETTINGS_FILENAME = ".overlay-settings.json"
KIND_UNFILED = "unfiled"
KIND_PROJECT = "project"
DEFAULT_START: "Dict[str, str]" = {KIND_UNFILED: "off", KIND_PROJECT: "on"}


class CoachMemory:
    def __init__(self, path: Path) -> None:
        self._path = Path(path)
        self._modes = dict(DEFAULT_START)
        self._modes.update(self._read())

    def _read(self) -> "Dict[str, str]":
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        if not isinstance(data, dict):
            return {}
        return {kind: mode for kind, mode in data.items() if kind in DEFAULT_START and mode in COACH_MODES}

    def start_mode(self, kind: str) -> str:
        return self._modes.get(kind, DEFAULT_START.get(kind, "on"))

    def remember(self, kind: str, mode: str) -> None:
        if kind not in DEFAULT_START or mode not in COACH_MODES:
            return
        if self._modes.get(kind) == mode and self._path.is_file():
            return
        self._modes[kind] = mode
        temp = self._path.with_name(self._path.name + ".tmp")
        try:
            temp.write_text(json.dumps(self._modes, indent=2, sort_keys=True), encoding="utf-8")
            os.replace(temp, self._path)
        except OSError as exc:
            logger.warning("could not save the coach start mode error_type=%s", type(exc).__name__)
            try:
                temp.unlink()
            except OSError:
                pass
