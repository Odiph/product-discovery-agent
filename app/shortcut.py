"""`python -m app shortcut [--remove] [--startup]`: icons that open the overlay.

Desktop and Start-menu shortcuts (`Product Discovery Agent.lnk`) to this
checkout's `start-overlay.bat`, with the app icon, the repo as working
directory and a minimized window (the bat keeps the console the overlay needs
to stop an interview). `--startup` also starts the overlay hidden in the tray
when you log on; it is off unless asked. `setup` creates the Desktop and
Start-menu ones on Windows once the launcher can run.

Made through PowerShell's `WScript.Shell` COM object, so no pywin32. Windows
only.
"""

from __future__ import annotations

import argparse
import base64
import subprocess
from pathlib import Path
from typing import Callable, Optional

SHORTCUT_NAME = "Product Discovery Agent.lnk"
REPO_ROOT = Path(__file__).resolve().parents[1]
LAUNCHER = "start-overlay.bat"
ICON_PATH = REPO_ROOT / "app" / "overlay" / "assets" / "app.ico"
WINDOW_MINIMIZED = 7
HIDDEN_ARGUMENT = "--hidden"
_FOLDERS = {"desktop": "Desktop", "start_menu": "Programs", "startup": "Startup"}


_PS_QUOTES = ("'", "‘", "’", "‚", "‛")


def _ps_quote(value: object) -> str:
    """A PowerShell single-quoted literal: nothing inside is interpreted, and
    every character PowerShell treats as a single quote (the typographic ones
    too) is written twice. Paths go in only this way."""
    text = str(value)
    for quote in _PS_QUOTES:
        text = text.replace(quote, quote * 2)
    return "'" + text + "'"


def _powershell(script: str, *, run: Callable = subprocess.run) -> str:
    """Runs `script` with `-EncodedCommand` (UTF-16LE base64), so a folder
    named in any language reaches PowerShell intact, and reads its output as
    UTF-8 for the same reason: Windows PowerShell 5.1 mangles both otherwise
    ("Área" came back as "Area", Hebrew as "?")."""
    full = "[Console]::OutputEncoding=[Text.Encoding]::UTF8;" + script
    encoded = base64.b64encode(full.encode("utf-16-le")).decode("ascii")
    result = run(["powershell.exe", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
                 capture_output=True, text=True, encoding="utf-8", check=True)
    return result.stdout


def known_folders(*, run: Callable = subprocess.run) -> "dict[str, Path]":
    """This user's Desktop, Start-menu Programs and Startup folders, as Windows
    reports them (OneDrive-redirected desktops included)."""
    script = ";".join(f"[Environment]::GetFolderPath('{name}')" for name in _FOLDERS.values())
    # One line per folder, by position. A folder Windows reports as blank is
    # LEFT OUT, never dropped from the list: dropping it would shift every
    # later folder into the wrong key (an icon in Startup instead of Programs).
    lines = [line.strip() for line in _powershell(script, run=run).splitlines()]
    return {key: Path(line) for key, line in zip(_FOLDERS, lines) if line}


def create_shortcut(lnk: Path, *, target: Path, arguments: str, icon: Path, workdir: Path,
                    run: Callable = subprocess.run) -> None:
    # WScript.Shell cannot SAVE to a path outside the system code page (a
    # Hebrew folder name fails), so the shortcut is written under a plain temp
    # name and then moved into place; Move-Item handles any name.
    script = (
        "$ErrorActionPreference='Stop';"
        "$tmp=[IO.Path]::Combine([IO.Path]::GetTempPath(),[Guid]::NewGuid().ToString()+'.lnk');"
        "try{"
        "$s=(New-Object -ComObject WScript.Shell).CreateShortcut($tmp);"
        f"$s.TargetPath={_ps_quote(target)};"
        f"$s.Arguments={_ps_quote(arguments)};"
        f"$s.WorkingDirectory={_ps_quote(workdir)};"
        f"$s.IconLocation={_ps_quote(f'{icon},0')};"
        f"$s.WindowStyle={WINDOW_MINIMIZED};"
        "$s.Description='Open the Product Discovery Agent overlay';"
        "$s.Save();"
        f"Move-Item -LiteralPath $tmp -Destination {_ps_quote(lnk)} -Force"
        "}finally{if(Test-Path -LiteralPath $tmp){Remove-Item -LiteralPath $tmp -Force}}"
    )
    _powershell(script, run=run)


def ensure_shortcuts(repo_root: Path, *, startup: bool, folders: "dict[str, Path]",
                     create: "Optional[Callable[..., None]]" = None) -> "list[Path]":
    """Creates whichever shortcuts are missing and returns them. An existing
    one is left alone (it may be the user's own edit)."""
    make = create or create_shortcut
    wanted = [("desktop", ""), ("start_menu", "")]
    if startup:
        wanted.append(("startup", HIDDEN_ARGUMENT))
    created: "list[Path]" = []
    for key, arguments in wanted:
        if key not in folders:
            continue  # Windows did not report this folder
        lnk = Path(folders[key]) / SHORTCUT_NAME
        if lnk.exists():
            continue
        make(lnk, target=Path(repo_root) / LAUNCHER, arguments=arguments,
             icon=Path(repo_root) / "app" / "overlay" / "assets" / "app.ico", workdir=Path(repo_root))
        created.append(lnk)
    return created


def remove_shortcuts(folders: "dict[str, Path]") -> "list[Path]":
    removed: "list[Path]" = []
    for folder in folders.values():
        lnk = Path(folder) / SHORTCUT_NAME
        if lnk.exists():
            lnk.unlink()
            removed.append(lnk)
    return removed


def add_parser(subparsers) -> None:
    parser = subparsers.add_parser(
        "shortcut",
        help="add Desktop and Start-menu icons that open the overlay (Windows); --remove deletes them",
    )
    parser.add_argument("--remove", action="store_true", help="delete the shortcuts this command made")
    parser.add_argument("--startup", action="store_true",
                        help="also start the overlay, hidden in the tray, when you log on")


def run_shortcut(args: argparse.Namespace) -> int:
    try:
        return _run_shortcut(args)
    except (subprocess.CalledProcessError, OSError) as exc:
        print(f"Could not change the shortcuts ({type(exc).__name__}). "
              "PowerShell may be blocked on this machine; start-overlay.bat still works.")
        return 1


def _run_shortcut(args: argparse.Namespace) -> int:
    folders = known_folders()
    if args.remove:
        removed = remove_shortcuts(folders)
        for lnk in removed:
            print(f"Removed: {lnk}")
        if not removed:
            print("No shortcuts to remove.")
        return 0
    created = ensure_shortcuts(REPO_ROOT, startup=args.startup, folders=folders)
    for lnk in created:
        print(f"Created: {lnk}")
    if not created:
        print("The shortcuts are already there.")
    print("Remove them with: python -m app shortcut --remove")
    return 0
