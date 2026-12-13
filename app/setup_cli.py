"""`python -m app setup`: what a fresh clone needs, checked, then the way
in: the mock interviews (free, no key) where this checkout has them, and
your own project.

Keys are reported as present or missing, never by value. There is no live
key check: one would cost money on every run, so it waits for a decision.
Audio devices are `python -m app precheck`'s job; this only
points there.
"""

from __future__ import annotations

import argparse
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Mapping, Optional

from app import config as config_mod
from app import project_meta
from app import projects as projects_mod
from app.demo_cli import DEMO_PROJECT

MIN_PYTHON = (3, 12)


@dataclass(frozen=True)
class Check:
    name: str
    ok: bool
    next_step: str = ""


def add_parser(subparsers) -> None:
    parser = subparsers.add_parser("setup", help="check this machine for a first run, then say what to try first")
    parser.add_argument("--no-shortcuts", action="store_true",
                        help="do not add the Desktop and Start-menu icons for the overlay (Windows)")


def _tk_check() -> Check:
    """macOS: Homebrew's Python ships without Tk, and the overlay is a Tk window."""
    try:
        import tkinter  # noqa: F401
        ok = True
    except ImportError:
        ok = False
    return Check("Tk for the overlay window", ok,
                 "brew install python-tk@3.12 (or use Python from python.org), then recreate the venv")


def checks(env: Mapping[str, str], *, python: "tuple[int, int]", in_venv: bool, seeded: bool,
           shipped: bool = True) -> "tuple[Check, ...]":
    """`shipped` is whether this checkout carries the mock interviews; the
    public distribution does not, so its checks never mention them."""
    wanted = ".".join(map(str, MIN_PYTHON))
    has_model = bool(env.get("ANTHROPIC_API_KEY") or env.get("COACH_BASE_URL"))
    base = (
        Check(f"Python {python[0]}.{python[1]}", tuple(python) >= MIN_PYTHON,
              f"install Python {wanted} or newer"),
        Check("Inside the project's venv", in_venv,
              ("py -3 -m venv .venv, then .venv\\Scripts\\python.exe -m pip install -r requirements.txt"
               if os.name == "nt" else
               "python3.12 -m venv .venv, then .venv/bin/python -m pip install -r requirements.txt")
              + " (docs/GUIDE.md, Setup)"),
        Check("Model access: ANTHROPIC_API_KEY (or COACH_BASE_URL)", has_model,
              "add ANTHROPIC_API_KEY to .env (see .env.example) to extract and judge your own interviews"
              + ("; the demo needs no key" if shipped else "")),
        Check("Recording transcription: SONIOX_API_KEY", bool(env.get("SONIOX_API_KEY")),
              "add SONIOX_API_KEY to .env for recordings; transcripts"
              + (" and the demo need none" if shipped else " need none")),
    )
    if sys.platform == "darwin":
        base += (_tk_check(),)
    if not shipped:
        return base
    return (*base, Check(f"Mock interviews loaded (projects/{DEMO_PROJECT})", seeded, "python -m app demo --yes"))


def render(results: "tuple[Check, ...]", *, shipped: bool = True) -> "list[str]":
    lines = [f"  {'ok  ' if check.ok else 'todo'}  {check.name}" + ("" if check.ok else f": {check.next_step}")
             for check in results]
    own = "python -m app author --project <name>"
    if not shipped:
        return ["First-run check:", *lines, "", f"Start your own project: {own}"]
    seeded = results[-1].ok
    first = (f"{config_mod.VENV_PYTHON} -m app hub --project {DEMO_PROJECT} (the mock interviews are loaded; or "
             f"{config_mod.VENV_PYTHON} -m app missed --project {DEMO_PROJECT} --group model)" if seeded else
             f"{config_mod.VENV_PYTHON} -m app demo --yes (12 mock interviews, already processed: no API call, no key)")
    return ["First-run check:", *lines, "", "Try it on the mock interviews:", f"  1. {first}",
            f"  2. Or start your own: {own}"]


def run(
    args: argparse.Namespace,
    *,
    repo_root: "Optional[Path]" = None,
    make_shortcuts: "Optional[Callable[[], list[Path]]]" = None,
) -> int:
    """`make_shortcuts` is passed by the live dispatch only (tests leave it
    out and touch no real Desktop). It runs on Windows, unless
    `--no-shortcuts`, and only when the launcher can actually start: the
    right Python inside the project's venv. Missing keys or an unloaded demo
    do not stop the overlay from opening, so they do not hold the icon back;
    a missing venv does, and an icon that can only show the bat's venv error
    would be worse than none."""
    config_mod.load_config()
    seeded = projects_mod.resolve(DEMO_PROJECT, repo_root=repo_root).node_dir.is_dir()
    shipped = project_meta.demo_shipped()
    python = sys.version_info[:2]
    in_venv = sys.prefix != sys.base_prefix
    results = checks(os.environ, python=python, in_venv=in_venv, seeded=seeded, shipped=shipped)
    print("\n".join(render(results, shipped=shipped)))
    root = Path(repo_root) if repo_root is not None else Path(__file__).resolve().parents[1]
    # The bat runs the repo's own .venv python and nothing else.
    launcher_ready = (tuple(python) >= MIN_PYTHON and in_venv
                      and (root / ".venv" / "Scripts" / "python.exe").is_file())
    if (make_shortcuts is not None and os.name == "nt" and launcher_ready
            and not getattr(args, "no_shortcuts", False)):
        try:
            created = make_shortcuts()
        except Exception as exc:  # noqa: BLE001 -- an icon must never fail the first-run check
            print("")
            print(f"Could not add the desktop icons ({type(exc).__name__}). "
                  "Try again with: python -m app shortcut")
            created = []
        if created:
            print("")
            for lnk in created:
                print(f"Created: {lnk}")
            print("Remove them with: python -m app shortcut --remove")
    if sys.platform == "darwin":
        print("")
        print(f"To open the overlay, double-click {root / 'start-overlay.command'} in Finder")
        print("(drag it to the Dock to keep it handy). The call's sound is recorded from")
        print("BlackHole: see docs/GUIDE.md, \"macOS\".")
    return 0
