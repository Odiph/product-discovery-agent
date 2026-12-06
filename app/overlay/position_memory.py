"""Where the floater pill was last left, so it comes back to the same spot.

Its own small git-ignored JSON file at the repo root, not `.overlay-settings.json`:
`CoachMemory` rewrites that file whole with only its own keys. Anything wrong (no
file, damaged, wrong shape, unwritable) means "no position", never an error.
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Dict, Optional, Tuple

logger = logging.getLogger(__name__)

POSITION_FILENAME = ".overlay-position.json"


class PositionMemory:
    def __init__(self, path: Path) -> None:
        self._path = Path(path)
        self._positions: "Dict[str, Tuple[int, int]]" = self._read()

    def _read(self) -> "Dict[str, Tuple[int, int]]":
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        if not isinstance(data, dict):
            return {}
        found = {}
        for name, value in data.items():
            if (isinstance(value, list) and len(value) == 2
                    and all(isinstance(v, int) and not isinstance(v, bool) for v in value)):
                found[name] = (value[0], value[1])
        return found

    def get(self, name: str) -> "Optional[Tuple[int, int]]":
        return self._positions.get(name)

    def remember(self, name: str, position: "Tuple[int, int]") -> None:
        self._positions = {**self._positions, name: (int(position[0]), int(position[1]))}
        temp = self._path.with_name(self._path.name + ".tmp")
        try:
            temp.write_text(json.dumps({k: list(v) for k, v in self._positions.items()}, indent=2),
                            encoding="utf-8")
            os.replace(temp, self._path)
        except OSError as exc:
            logger.warning("could not save the floater position error_type=%s", type(exc).__name__)
            try:
                temp.unlink()
            except OSError:
                pass
