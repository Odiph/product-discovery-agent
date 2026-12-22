"""What COPY DEBRIEF COMMAND puts on the clipboard.

A sentence, never a bare `/discovery:debrief ...`: Claude Code answers a
message that starts with an unknown slash command itself ("Unknown command")
and never shows it to Claude, so nobody was there to say that the plugin was
missing (a real call, 2026-12-22). Written as a request, it always reaches
Claude, which runs the command or gives the operator the repair steps.
"""

from __future__ import annotations

import sys
from pathlib import Path, PureWindowsPath

REPO_ROOT = Path(__file__).resolve().parents[2]
DEBRIEF_COMMAND = "/discovery:debrief"

_PROMPT = """\
Debrief my recorded call {call}: run {command} {call}

If that command is not available, or the discovery-copilot server it needs is missing or fails, stop. Do not look for the call's files yourself or write a debrief without them. Tell me what is missing and offer to fix it, running only the steps that are needed and only after I say yes:

1. {set_home}
2. claude plugin marketplace add "{marketplace}"
3. claude plugin install discovery@discovery-copilot-local
If the plugin is already installed but has no debrief command, run step 2 again so that it uses this checkout, then: claude plugin marketplace update discovery-copilot-local, and: claude plugin update discovery@discovery-copilot-local. If the call is not found, first check that DISCOVERY_COPILOT_HOME is {home}.

Then tell me to quit Claude Code and the terminal or editor it runs in completely, open them again, and paste this message once more."""


def debrief_prompt(project: str, session_dir: str, *, checkout: "Path | str" = REPO_ROOT,
                   platform: str = sys.platform) -> str:
    """The request for this call. The folder name is the session id, and
    `PureWindowsPath` splits on either slash, so a macOS path works too."""
    home = str(checkout)
    windows = platform == "win32"
    separator = "\\" if windows else "/"
    return _PROMPT.format(
        call=f"{project}/{PureWindowsPath(session_dir).name}",
        command=DEBRIEF_COMMAND,
        home=home,
        set_home=(f'setx DISCOVERY_COPILOT_HOME "{home}"' if windows else
                  f'add these two lines to ~/.zshrc: export DISCOVERY_COPILOT_HOME="{home}" '
                  'and export DISCOVERY_COPILOT_PYTHON="bin/python"'),
        marketplace=separator.join((home, "integrations", "claude-code")),
    )
