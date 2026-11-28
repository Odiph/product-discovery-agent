"""One overlay at a time, and a second launch brings the running one forward.

Why: two overlays could start two interviews, and two PyAudio instances on one
machine is an uncatchable access violation that destroys the first session.

How: a Windows named mutex says "an overlay runs"; a named auto-reset event is
how a second launch (desktop icon, Start menu, the bat) asks it to show
itself. Both are kernel objects that vanish with the process: no port, no
socket, no lock file, so "zero services" stays true and a crash never leaves a
stale lock behind.
"""

from __future__ import annotations

import ctypes
import threading
from ctypes import wintypes
from typing import Any, Callable, Optional

MUTEX_NAME = "Local\\ProductDiscoveryAgent.Overlay"
SHOW_EVENT_NAME = "Local\\ProductDiscoveryAgent.Overlay.Show"
INTERVIEW_MUTEX_NAME = "Local\\ProductDiscoveryAgent.Interview"
EXIT_SIGNALLED = 0
EXIT_NONE_RUNNING = 3

_ERROR_ALREADY_EXISTS = 183
_EVENT_MODIFY_STATE = 0x0002
_SYNCHRONIZE = 0x00100000
_INFINITE = 0xFFFFFFFF
_WAIT_OBJECT_0 = 0


def _kernel32() -> Any:
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
    k.CreateMutexW.restype = wintypes.HANDLE
    k.CreateEventW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
    k.CreateEventW.restype = wintypes.HANDLE
    k.OpenEventW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
    k.OpenEventW.restype = wintypes.HANDLE
    k.SetEvent.argtypes = [wintypes.HANDLE]
    k.SetEvent.restype = wintypes.BOOL
    k.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    k.WaitForSingleObject.restype = wintypes.DWORD
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    k.CloseHandle.restype = wintypes.BOOL
    return k


class SingleInstance:
    def __init__(self, mutex_name: str = MUTEX_NAME, event_name: "Optional[str]" = SHOW_EVENT_NAME) -> None:
        self._mutex_name = mutex_name
        self._event_name = event_name
        self._k = _kernel32()
        self._mutex: Optional[int] = None
        self._event: Optional[int] = None
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()

    def acquire(self) -> bool:
        """True when this is the only overlay. A second caller gets False and
        its handle is closed at once, so it never keeps the mutex alive."""
        handle = self._k.CreateMutexW(None, False, self._mutex_name)
        if not handle:
            raise ctypes.WinError(ctypes.get_last_error())
        if ctypes.get_last_error() == _ERROR_ALREADY_EXISTS:
            self._k.CloseHandle(handle)
            return False
        self._mutex = handle
        if self._event_name is None:
            return True
        # Created here, not in `listen`, so a launch racing the window build
        # can already signal and the request is kept (the event stays set).
        event = self._k.CreateEventW(None, False, False, self._event_name)
        if not event:
            error = ctypes.get_last_error()
            self.release()
            raise ctypes.WinError(error)
        self._event = event
        return True

    def signal_show(self) -> bool:
        """Asks the running overlay to show itself. False when none runs."""
        handle = self._k.OpenEventW(_EVENT_MODIFY_STATE | _SYNCHRONIZE, False, self._event_name)
        if not handle:
            return False
        try:
            return bool(self._k.SetEvent(handle))
        finally:
            self._k.CloseHandle(handle)

    def listen(self, on_show: Callable[[], None]) -> None:
        """Calls `on_show` (from a daemon thread) each time a second launch
        signals. The callback must hand the work to the Tk thread."""
        if self._event is None:
            raise RuntimeError("listen() needs acquire() first")
        event = self._event

        def _loop() -> None:
            while not self._stop.is_set():
                if self._k.WaitForSingleObject(event, _INFINITE) != _WAIT_OBJECT_0:
                    # WAIT_FAILED (a closed handle, say): stop listening rather
                    # than loop forever asking the window to show itself.
                    return
                if self._stop.is_set():
                    return
                on_show()

        self._thread = threading.Thread(target=_loop, name="overlay-show-listener", daemon=True)
        self._thread.start()

    def release(self) -> None:
        self._stop.set()
        if self._event is not None:
            self._k.SetEvent(self._event)  # wake the listener so it can see the stop
            if self._thread is not None:
                self._thread.join(2.0)
            self._k.CloseHandle(self._event)
            self._event = None
        if self._mutex is not None:
            self._k.CloseHandle(self._mutex)
            self._mutex = None


INTERVIEW_MUTEX_ENV = "APP_INTERVIEW_MUTEX_NAME"


def interview_mutex_name() -> str:
    """The real name, unless the test suite set its own: tests start real
    interviews (some as child processes) and must never block, or be blocked
    by, the operator's real recording."""
    import os

    return os.environ.get(INTERVIEW_MUTEX_ENV) or INTERVIEW_MUTEX_NAME


def claim_interview() -> "Optional[SingleInstance]":
    """One INTERVIEW at a time, however it was started (overlay, console, a
    terminal). The overlay's mutex covers overlays only: an overlay killed in
    Task Manager leaves its interview recording, and two PyAudio instances is
    an uncatchable access violation that destroys the first session. Returns
    the held claim, or `None` when another interview holds it."""
    claim = SingleInstance(mutex_name=interview_mutex_name(), event_name=None)
    return claim if claim.acquire() else None


def show_running(instance: "SingleInstance") -> int:
    """`overlay --show-running`: the bat's first pass. 0 after signalling a
    running overlay (the bat then exits, leaving no console behind), 3 when
    none runs (the bat relaunches minimized and starts one)."""
    return EXIT_SIGNALLED if instance.signal_show() else EXIT_NONE_RUNNING


if __name__ == "__main__":
    # The bat's first pass: `python -m app.overlay.single_instance`. Imports
    # nothing but this module, so a click costs a fraction of a second instead
    # of the ~3 s that loading all of `app.main` took (review, 2026-11-26).
    import sys

    sys.exit(show_running(SingleInstance()))
