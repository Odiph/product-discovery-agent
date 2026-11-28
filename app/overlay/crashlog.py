"""The overlay's crash log: `logs/overlay-<YYYYMMDDTHHMMSS>.log` at the repo root.

Why it exists: on 2026-11-25 a real attempt died in its first second and the
only record was the launcher's minimized console, already closed. The overlay
relays every line the interview child prints through the logger
(`app.overlay.session interview: ...`), so one file handler on the root logger
captures the child too. `faulthandler` writes native crashes (a PyAudio access
violation, for instance) into the same file.

What goes in: exactly the lines the console already shows. Gate 12 keeps the
interview's own lines free of transcript text; nothing here logs more.
`logs/` is git-ignored, outside the public manifest and outside `export`.
"""

from __future__ import annotations

import faulthandler
import logging
import sys
import threading
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

LOG_DIR_NAME = "logs"
KEEP_LOGS = 20
LOG_PREFIX = "overlay-"
LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s %(message)s"
LOG_MAX_BYTES = 20 * 1024 * 1024
"""One overlay run's log stops growing here (a tray-resident overlay spans
many interviews). A crash stack still lands: faulthandler writes to the file
directly, past the cap."""


class _CappedFileHandler(logging.FileHandler):
    def __init__(self, path: Path, *, max_bytes: int) -> None:
        super().__init__(path, encoding="utf-8")
        self._max_bytes = max_bytes
        self._capped = False

    def emit(self, record: logging.LogRecord) -> None:
        if self._capped:
            return
        try:
            size = self.stream.tell()
        except (OSError, ValueError):
            size = 0
        if size >= self._max_bytes:
            self._capped = True
            self.stream.write(f"--- log capped at {self._max_bytes} bytes; later lines are on the console only ---\n")
            self.flush()
            return
        super().emit(record)

logger = logging.getLogger(__name__)


def _rotate(log_dir: Path, *, keep_older: int) -> None:
    """Deletes the oldest `overlay-*.log` files so `keep_older` remain. The
    names sort by time, so name order is age order."""
    existing = sorted(log_dir.glob(f"{LOG_PREFIX}*.log"))
    for stale in existing[: max(0, len(existing) - keep_older)]:
        try:
            stale.unlink()
        except OSError as exc:
            logger.warning("could not delete old overlay log error_type=%s", type(exc).__name__)


def _install_exception_hooks() -> None:
    def _log_uncaught(exc_type, exc_value, exc_traceback) -> None:
        logger.critical("uncaught exception in the overlay", exc_info=(exc_type, exc_value, exc_traceback))

    def _log_thread(args: "threading.ExceptHookArgs") -> None:
        logger.critical(
            "uncaught exception in overlay thread %s", getattr(args.thread, "name", "?"),
            exc_info=(args.exc_type, args.exc_value, args.exc_traceback),
        )

    sys.excepthook = _log_uncaught
    threading.excepthook = _log_thread


def open_overlay_log(repo_root: Path, *, now: datetime) -> Optional[Path]:
    """Starts this overlay run's log file and returns its path, or `None` when
    the folder cannot be written (the overlay still runs: a missing log must
    never cost a call). Keeps the `KEEP_LOGS` newest files, this one included."""
    log_dir = Path(repo_root) / LOG_DIR_NAME
    path = log_dir / f"{LOG_PREFIX}{now.strftime('%Y%m%dT%H%M%S')}.log"
    try:
        log_dir.mkdir(parents=True, exist_ok=True)
        _rotate(log_dir, keep_older=KEEP_LOGS - 1)
        handler = _CappedFileHandler(path, max_bytes=LOG_MAX_BYTES)
    except OSError as exc:
        logger.warning("overlay log not written (%s): %s", type(exc).__name__, log_dir)
        return None
    handler.setFormatter(logging.Formatter(LOG_FORMAT))
    root = logging.getLogger()
    root.addHandler(handler)
    if root.level > logging.INFO or root.level == logging.NOTSET:
        root.setLevel(logging.INFO)
    # The handler's stream stays open for the life of the process, which is
    # what faulthandler needs: it writes from a signal context, no Python.
    faulthandler.enable(file=handler.stream)
    _install_exception_hooks()
    return path


def install_tk_exception_logging(root: Any) -> None:
    """Tk swallows exceptions raised in callbacks (prints them to stderr);
    route them into the log instead."""

    def _report(exc_type, exc_value, exc_traceback) -> None:
        logger.error("exception in an overlay callback", exc_info=(exc_type, exc_value, exc_traceback))

    root.report_callback_exception = _report
