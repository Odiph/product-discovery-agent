"""`python -m app overlay` -- the assembled overlay.

Nothing but wiring. Every decision lives in `model.py` (what to show),
`window.py` (how to draw it), `session.py` (how to supervise an interview) and
`controller.py` (the loop). This file exists so those four can each be tested
without any of the others.
"""

from __future__ import annotations

import argparse
import logging
import queue
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Optional, Sequence

from app import config as config_mod
from app import project_meta
from app import projects as projects_mod
from app.overlay import crashlog
from app.overlay.coach_memory import SETTINGS_FILENAME, CoachMemory
from app.overlay.position_memory import POSITION_FILENAME, PositionMemory
from app.overlay.controller import OverlayController
from app.overlay.session import InterviewSession
from app.overlay.single_instance import EXIT_SIGNALLED, SingleInstance, show_running

logger = logging.getLogger(__name__)

REPO_ROOT = Path(__file__).resolve().parents[2]


def active_projects() -> "tuple[str, ...]":
    """The projects offered in the picker.

    Every node in the tree, ordered by `project_meta.for_picker` so the
    unfiled bucket lands LAST rather than at the top, where `_`'s sort order
    would otherwise put it and where the first row reads as the default.

    The bucket is created here rather than at install time because this runs
    on every press of the record button: a fresh clone, or a tree the operator
    deleted, gets it back without a reinstall."""
    project_meta.ensure_unfiled()
    return tuple(node.path for node in project_meta.for_picker(projects_mod.list_projects()))


def parse_overlay_args(argv: "Optional[Sequence[str]]") -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="python -m app overlay")
    parser.add_argument("--hidden", action="store_true",
                        help="start in the tray without showing the window (the Startup shortcut)")
    parser.add_argument("--show-running", action="store_true",
                        help="bring a running overlay forward; exit 0 if one ran, 3 if none")
    return parser.parse_args(list(argv or ()))


def run(
    argv: "Optional[Sequence[str]]" = None,
    *,
    instance_factory: "Callable[[], Any]" = SingleInstance,
    open_log: "Callable[..., Optional[Path]]" = crashlog.open_overlay_log,
    start_ui: "Optional[Callable[..., int]]" = None,
) -> int:
    """One overlay, ever. The mutex comes FIRST -- before the log is opened
    and old logs rotated -- so repeated icon clicks never push a real crash
    log out of the ones kept, and a second launch costs nothing but a signal."""
    args = parse_overlay_args(argv)
    logging.basicConfig(level=logging.INFO, format=crashlog.LOG_FORMAT)
    if args.show_running:
        return show_running(instance_factory())
    instance = instance_factory()
    if not instance.acquire():
        instance.signal_show()
        print("The overlay is already running; brought it forward.")
        return EXIT_SIGNALLED
    try:
        log_path = open_log(REPO_ROOT, now=datetime.now())
        return (start_ui or _start_ui)(instance, log_path, hidden=args.hidden)
    finally:
        instance.release()


def _start_ui(
    instance: Any,
    log_path: "Optional[Path]",
    *,
    hidden: bool,
    window_factory: "Optional[Callable[..., Any]]" = None,
    tray_factory: "Optional[Callable[..., Any]]" = None,
    controller_factory: "Callable[..., OverlayController]" = OverlayController,
    splash_factory: "Optional[Callable[..., Any]]" = None,
) -> int:
    if window_factory is None:
        # Imported here: tkinter must not be a module-scope import on a
        # machine with no display (app.main imports this module lazily too).
        from app.overlay.window import OverlayWindow as window_factory
    if tray_factory is None:
        from app.overlay.tray import Tray as tray_factory

    cfg = config_mod.load_config()
    log_name = log_path.name if log_path is not None else None
    tray_running = [False]

    def _start(
        project: str,
        events: "queue.Queue",
        *,
        coached: bool = True,
        loopback_only: bool = False,
        general_coach: bool = False,
        coach_start: str = "on",
    ) -> InterviewSession:
        session = InterviewSession(
            project, events=events, port=cfg.app_port, coached=coached,
            loopback_only=loopback_only, general_coach=general_coach,
            coach_start=coach_start, log_name=log_name,
        )
        session.start()
        return session

    window = window_factory(
        on_record_pressed=lambda: controller.on_record_pressed(),
        on_project_chosen=lambda p, loopback_only=False, record_only=False: controller.on_project_chosen(
            p, loopback_only=loopback_only, record_only=record_only
        ),
        on_stop_pressed=lambda: controller.on_stop_pressed(),
        on_mic_toggled=lambda: controller.on_mic_toggled(),
        on_coach_mode=lambda mode: controller.on_coach_mode(mode),
        on_coach_hide=lambda: controller.on_coach_hide(),
        on_skip=lambda: controller.on_skip(),
        on_undo_skip=lambda: controller.on_undo_skip(),
        on_mark_asked=lambda: controller.on_mark_asked(),
        # Lambdas, all of them, because `controller` and `_close` are defined
        # BELOW: passing a bare name here raises UnboundLocalError.
        # With no tray there is nowhere to hide to: Escape quits instead.
        on_hide=lambda: (controller.on_hide_requested() if tray_running[0]
                         else controller.on_quit_requested(_close)),
        on_quit=lambda: controller.on_quit_requested(_close),
        on_quit_confirmed=lambda: controller.on_quit_confirmed(),
        on_quit_cancelled=lambda: controller.on_quit_cancelled(),
        position_memory=PositionMemory(REPO_ROOT / POSITION_FILENAME),
    )
    # The loading banner comes first on every launch the user can see
    # (2026-12-06). The overlay is withdrawn at once, before Tk draws anything,
    # and shown when the banner is done. A logon start (`--hidden`) has nobody
    # watching, so it gets no banner.
    use_banner = not hidden
    if use_banner:
        window.hide()
    controller = controller_factory(
        window=window, list_projects=active_projects, start_session=_start,
        coach_memory=CoachMemory(REPO_ROOT / SETTINGS_FILENAME),
    )
    tray = tray_factory(
        on_open=lambda: controller.post(controller.on_show_requested),
        # Asks first mid-recording (the user, 2026-11-27); quits at once otherwise.
        on_quit=lambda: controller.post(lambda: controller.on_tray_quit_requested(_close)),
    )

    def _close() -> None:
        # Quitting the overlay is never a reason to abandon a session: the
        # controller has already stopped a live interview cleanly. The window
        # goes even if the tray will not stop (2026-11-28): otherwise the
        # overlay looks frozen and keeps its single-instance mutex.
        try:
            tray.stop()
        finally:
            window.root.destroy()

    crashlog.install_tk_exception_logging(window.root)
    instance.listen(lambda: controller.post(controller.on_show_requested))
    try:
        tray.start()
        tray_running[0] = True
    except Exception as exc:  # noqa: BLE001 -- a tray is a convenience; recording is the job
        # pystray missing from an older venv, an unreadable icon, a shell with
        # no notification area: run as before, without a tray, never not at all.
        logger.warning("tray icon not available, running without it (%s: %s)", type(exc).__name__, exc)
    window.render(controller.state)
    window.place_top_right()
    if hidden and tray_running[0]:
        window.hide()
    if use_banner:
        _open_banner(window, splash_factory)
    controller.attach(window.root)
    print("Overlay running. In the tray when hidden; Escape hides, Ctrl+Q or the tray's Quit quits.")
    if log_path is not None:
        print(f"Log: {log_path}")
    try:
        window.root.mainloop()
    finally:
        # pystray runs its own thread, which keeps the process alive: however
        # the Tk loop ends (Quit, a crash, a destroyed root), the icon goes too,
        # or the overlay never exits. Found live 2026-11-26. `stop` is idempotent.
        tray.stop()
    return 0


def _open_banner(window: Any, splash_factory: "Optional[Callable[..., Any]]") -> None:
    """Shows the loading banner over the withdrawn overlay, which appears when
    the banner is done. A banner is never a reason not to record: if it cannot
    be built or started, the overlay is shown at once."""

    def _reveal() -> None:
        window.show()
        # Placed again now it is mapped: a withdrawn window may report no width.
        window.place_top_right()

    try:
        if splash_factory is None:
            from app.overlay.splash import build as splash_factory
        banner = splash_factory(window.root, on_done=_reveal)
        banner.start()
        # Everything the overlay needs is built by now; only Tk's loop is left.
        banner.mark_ready()
    except Exception as exc:  # noqa: BLE001 -- see the docstring
        logger.warning("loading banner not available, opening the overlay (%s: %s)",
                       type(exc).__name__, exc)
        window.show()


if __name__ == "__main__":
    sys.exit(run(sys.argv[1:]))
