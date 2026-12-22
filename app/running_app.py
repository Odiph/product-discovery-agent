"""Whether this app is running somewhere else on the machine.

A rename moves a project's folder. A hub, an extraction or an open overlay
holds the old path in memory and would create the old folder again with its
next save, splitting a call from its findings. So the rename asks first.
The MCP server (`app.mcp`) only reads and is not counted.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from typing import Optional

# The interpreter, then `-m app`: an editor or shell that mentions it is not it.
_APP = re.compile(r"(?i:^\S*[^\"]*python[\w.]*\"?)\s(?:-\S+\s+)*-m\s+\"?app(?:\.overlay[\w.]*)?\"?(?:\s|$)")
_WINDOWS = ("[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-CimInstance Win32_Process -Filter "
            "\"Name like 'python%'\" | ForEach-Object { \"$($_.ProcessId) $($_.CommandLine)\" }")
TIMEOUT_S = 20


def _listing() -> str:
    command = (["powershell", "-NoProfile", "-NonInteractive", "-Command", _WINDOWS]
               if sys.platform == "win32" else ["ps", "-axww", "-o", "pid=,command="])
    return subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace",
                          timeout=TIMEOUT_S, check=True).stdout


def processes(listing: "Optional[str]" = None) -> "Optional[tuple[str, ...]]":
    """The ids of other processes running the app; `None` when it cannot be told.
    This process and its parent (a Windows venv starts Python twice) are not
    counted."""
    if listing is None:
        try:
            listing = _listing()
        except (OSError, subprocess.SubprocessError):
            return None
    own = {str(os.getpid()), str(os.getppid())}
    rows = (line.strip().split(" ", 1) for line in listing.splitlines() if line.strip())
    return tuple(row[0] for row in rows if len(row) == 2 and row[0] not in own and _APP.search(row[1]))
