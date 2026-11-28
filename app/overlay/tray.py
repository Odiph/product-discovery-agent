"""The overlay's Windows tray icon: Open (the default click) and Quit.

The tray does not list projects or start recordings: it shows the overlay,
whose picker stays the only place a project is chosen (the user, 2026-11-25:
"tray just opens the project picker"). Both menu actions run on pystray's own
thread, so the callbacks given here must hand their work to the Tk thread
(`OverlayController.post`).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Optional

ICON_PATH = Path(__file__).resolve().parent / "assets" / "app.ico"
TRAY_NAME = "product-discovery-agent"
TRAY_TITLE = "Product Discovery Agent"


class Tray:
    def __init__(
        self,
        *,
        on_open: "Callable[[], None]",
        on_quit: "Callable[[], None]",
        icon_path: Path = ICON_PATH,
        backend: "Optional[Any]" = None,
    ) -> None:
        self._on_open = on_open
        self._on_quit = on_quit
        self._icon_path = icon_path
        self._backend = backend
        self._icon: "Optional[Any]" = None

    def start(self) -> None:
        backend = self._backend
        if backend is None:
            import pystray as backend  # imported here: Windows desktop only

        image = None
        if self._backend is None:
            from PIL import Image

            image = Image.open(self._icon_path)
        menu = backend.Menu(
            backend.MenuItem("Open", lambda _icon, _item: self._on_open(), default=True),
            backend.MenuItem("Quit", lambda _icon, _item: self._on_quit()),
        )
        self._icon = backend.Icon(TRAY_NAME, image, TRAY_TITLE, menu=menu)
        self._icon.run_detached()

    def stop(self) -> None:
        if self._icon is not None:
            self._icon.stop()
            self._icon = None
