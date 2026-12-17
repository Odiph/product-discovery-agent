"""The overlay's Windows tray icon: Open (the default click), New call, Star on
GitHub, Send feedback, and Quit.

The tray does not list projects or start recordings: it shows the overlay,
whose picker stays the only place a project is chosen (the user, 2026-11-25:
"tray just opens the project picker"). Both menu actions run on pystray's own
thread, so the callbacks given here must hand their work to the Tk thread
(`OverlayController.post`).
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Callable, Optional

from app.overlay.links import FEEDBACK_URL, REPO_URL, open_url

logger = logging.getLogger(__name__)

ICON_PATH = Path(__file__).resolve().parent / "assets" / "app.ico"
TRAY_NAME = "product-discovery-agent"
TRAY_TITLE = "Product Discovery Agent"


class Tray:
    def __init__(
        self,
        *,
        on_open: "Callable[[], None]",
        on_quit: "Callable[[], None]",
        on_new_call: "Optional[Callable[[], None]]" = None,
        on_star: "Optional[Callable[[], None]]" = None,
        on_feedback: "Optional[Callable[[], None]]" = None,
        icon_path: Path = ICON_PATH,
        backend: "Optional[Any]" = None,
    ) -> None:
        self._on_open = on_open
        self._on_quit = on_quit
        # Straight to the NEW CALL picker (UX redesign phase 1). Left out, it
        # does what Open does.
        self._on_new_call = on_new_call or on_open
        # Opening a browser is safe from pystray's thread, so these need no
        # hand-off to Tk. `open_url` is looked up at call time (tests patch it).
        self._on_star = on_star or (lambda: open_url(REPO_URL))
        self._on_feedback = on_feedback or (lambda: open_url(FEEDBACK_URL))
        self._icon_path = icon_path
        self._backend = backend
        self._icon: "Optional[Any]" = None

    def start(self) -> None:
        backend = self._backend
        if backend is None:
            import sys

            if sys.platform == "darwin":
                # pystray's macOS backend must own the main thread, which Tk
                # already does; `run_detached` there can take the process down
                # rather than raise. The overlay runs without a tray instead
                # (Escape quits), which `__main__` already handles.
                raise RuntimeError("the tray icon is not supported on macOS yet")
            import pystray as backend  # imported here: Windows desktop only

        image = None
        if self._backend is None:
            from PIL import Image

            image = Image.open(self._icon_path)
        menu = backend.Menu(
            backend.MenuItem("Open", lambda _icon, _item: self._on_open(), default=True),
            backend.MenuItem("New call", lambda _icon, _item: self._on_new_call()),
            backend.MenuItem("Star on GitHub", lambda _icon, _item: self._on_star()),
            backend.MenuItem("Send feedback", lambda _icon, _item: self._on_feedback()),
            backend.MenuItem("Quit", lambda _icon, _item: self._on_quit()),
        )
        self._icon = backend.Icon(TRAY_NAME, image, TRAY_TITLE, menu=menu)
        self._icon.run_detached()

    def notify(self, title: str, message: str) -> None:
        """A Windows notification from the icon (pystray's `Icon.notify`).
        Nothing when the icon is not running; a failure is logged by type
        only, never raised: a notification is a convenience. Safe from any
        thread (pystray posts it to its own)."""
        icon = self._icon
        if icon is None:
            return
        try:
            icon.notify(message, title)
        except Exception as exc:  # noqa: BLE001 -- see the docstring
            logger.warning("tray notification failed error_type=%s", type(exc).__name__)

    def stop(self) -> None:
        if self._icon is not None:
            self._icon.stop()
            self._icon = None
