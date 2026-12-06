"""`pythonw.exe -m app.overlay.launch [--hidden]`: what the desktop icon runs.

Its one job is to start the overlay in a console that is never shown. The
console has to EXIST: the overlay stops an interview by sending CTRL_BREAK to
the interview's process group (`app/overlay/session.py`), and that call only
works from a process that owns a console. Under `pythonw.exe` alone there is
none, and Stop silently stops stopping. Until 2026-12-06 that is why clicking
the icon left an empty black console in the taskbar; now the console is
created hidden instead (`hidden_console_options`), and the overlay's own
loading banner is the first thing the user sees.

This process has no window and no console, so nothing it prints is seen. It
waits for the overlay, and if the overlay fails it says so in a plain error
box that names the newest log. The same goes if Python itself cannot start.
A failed launch is never silent.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Callable, Optional, Sequence

from app.overlay.single_instance import EXIT_SIGNALLED

REPO_ROOT = Path(__file__).resolve().parents[2]
SW_HIDE = 0
ERROR_TITLE = "Product Discovery Agent"
MB_ICONERROR = 0x10
MB_SETFOREGROUND = 0x10000
MB_TOPMOST = 0x40000
# A log is this launch's if it was written after the launch began, less this
# much for coarse file timestamps.
LOG_CLOCK_SLACK_S = 2.0


def overlay_command(repo_root: Path, args: "Sequence[str]") -> "list[str]":
    """The console interpreter (python.exe, not pythonw.exe), so the overlay
    owns the hidden console it is started in.

    `-m app.overlay`, the overlay's own entry point, and not `-m app overlay`:
    that one imports the whole command-line app (`app.main`) first, measured
    2026-12-06 at about 3s of nothing on screen before the banner could
    appear. Both end in the same `app.overlay.__main__.run`."""
    python = Path(repo_root) / ".venv" / "Scripts" / "python.exe"
    return [str(python), "-u", "-m", "app.overlay", *args]


def hidden_console_options() -> dict:
    """A NEW console, created hidden: it exists for CTRL_BREAK, nobody sees it."""
    startupinfo = subprocess.STARTUPINFO()
    startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startupinfo.wShowWindow = SW_HIDE
    return {"creationflags": subprocess.CREATE_NEW_CONSOLE, "startupinfo": startupinfo}


def newest_log(logs_dir: Path, *, since: "Optional[float]" = None) -> "Optional[Path]":
    """The newest overlay log, written at or after `since` when given. An
    overlay that dies before opening its own log (an import error, a missing
    package after an update) must not send the user to an older run's log."""
    logs = [p for p in Path(logs_dir).glob("overlay-*.log") if since is None or p.stat().st_mtime >= since]
    logs.sort(key=lambda p: p.stat().st_mtime)
    return logs[-1] if logs else None


def failure_message(returncode: int, log: "Optional[Path]") -> "Optional[str]":
    if returncode in (0, EXIT_SIGNALLED):
        return None
    head = f"The overlay could not start (exit code {returncode})."
    if log is None:
        return f"{head}\n\nNo log was written. Run start-overlay.bat to see the error."
    return f"{head}\n\nThe details are in:\n{log}"


def _tk_error_box(message: str) -> None:
    import tkinter as tk
    from tkinter import messagebox

    root = tk.Tk()
    root.withdraw()
    try:
        messagebox.showerror(ERROR_TITLE, message, parent=root)
    finally:
        root.destroy()


def error_box(
    message: str,
    *,
    message_box: "Optional[Callable[..., int]]" = None,
    fallback: "Callable[[str], None]" = _tk_error_box,
) -> None:
    """A native Windows message box, on top and in front. Not Tk: a broken
    Tcl install is one of the ways the overlay fails, and a box that needs Tk
    would then fail silently too. Tk is only the fallback."""
    try:
        if message_box is None:
            import ctypes

            message_box = ctypes.windll.user32.MessageBoxW
        message_box(None, message, ERROR_TITLE, MB_ICONERROR | MB_SETFOREGROUND | MB_TOPMOST)
    except Exception:  # noqa: BLE001 -- no user32 (not Windows): try Tk
        fallback(message)


def main(
    argv: "Optional[Sequence[str]]" = None,
    *,
    repo_root: Path = REPO_ROOT,
    popen: "Callable[..., subprocess.Popen]" = subprocess.Popen,
    show_error: "Callable[[str], None]" = error_box,
) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    command = overlay_command(repo_root, args)
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}
    options = hidden_console_options() if sys.platform == "win32" else {}
    started = time.time() - LOG_CLOCK_SLACK_S
    try:
        process = popen(command, cwd=str(repo_root), env=env, **options)
    except OSError as exc:
        show_error(f"The overlay could not start: {command[0]} could not be run "
                   f"({type(exc).__name__}).\n\nRun start-overlay.bat to see the error.")
        return 1
    returncode = process.wait()
    message = failure_message(returncode, newest_log(Path(repo_root) / "logs", since=started))
    if message is not None:
        show_error(message)
    return returncode


if __name__ == "__main__":
    sys.exit(main())
