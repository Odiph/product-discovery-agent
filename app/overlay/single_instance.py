"""One overlay at a time, and a second launch brings the running one forward.

Why: two overlays could start two interviews, and two PyAudio instances on one
machine is an uncatchable access violation that destroys the first session.

How: a Windows named mutex says "an overlay runs"; a named auto-reset event is
how a second launch (desktop icon, Start menu, the bat) asks it to show
itself. Both are kernel objects that vanish with the process: no port, no
socket, no lock file, so "zero services" stays true and a crash never leaves a
stale lock behind.

macOS (and other POSIX systems) have no named mutex. There an advisory
`flock` on a file in the temp folder stands in for the mutex -- the kernel
drops it when the process dies, so a crash still leaves no stale lock -- and
a Unix-domain socket next to it stands in for the show event.
"""

from __future__ import annotations

import ctypes
import hashlib
import os
import socket
import sys
import tempfile
import threading
from typing import Any, Callable, Optional

if sys.platform == "win32":  # pragma: no cover -- Windows only
    from ctypes import wintypes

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


class _WindowsSingleInstance:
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


def _posix_path(name: str, suffix: str) -> str:
    """A short, safe path in the temp folder for a Windows-style object name.
    Hashed, because a Unix socket path must stay under ~104 bytes."""
    digest = hashlib.sha256(f"{os.getuid()}:{name}".encode()).hexdigest()[:16]
    return os.path.join(tempfile.gettempdir(), f"pda-{digest}{suffix}")


class _PosixSingleInstance:
    """The same contract as the Windows class, over `flock` and a socket."""

    def __init__(self, mutex_name: str = MUTEX_NAME, event_name: "Optional[str]" = SHOW_EVENT_NAME) -> None:
        self._lock_path = _posix_path(mutex_name, ".lock")
        self._sock_path = _posix_path(event_name, ".sock") if event_name is not None else None
        self._lock_fd: Optional[int] = None
        self._server: Optional[socket.socket] = None
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()

    def acquire(self) -> bool:
        import fcntl

        fd = os.open(self._lock_path, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            os.close(fd)
            return False
        self._lock_fd = fd
        if self._sock_path is None:
            return True
        # We hold the lock, so any socket file left here is a dead overlay's.
        try:
            os.unlink(self._sock_path)
        except FileNotFoundError:
            pass
        server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            server.bind(self._sock_path)
            os.chmod(self._sock_path, 0o600)
            server.listen(4)
        except OSError:
            server.close()
            self.release()
            raise
        self._server = server
        return True

    def signal_show(self) -> bool:
        if self._sock_path is None:
            return False
        client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        client.settimeout(2.0)
        try:
            # The connection IS the signal: the listener acts on accept and
            # closes at once, so nothing is sent (a send could race that close).
            client.connect(self._sock_path)
            return True
        except OSError:
            return False
        finally:
            client.close()

    def listen(self, on_show: Callable[[], None]) -> None:
        if self._server is None:
            raise RuntimeError("listen() needs acquire() first")
        server = self._server

        def _loop() -> None:
            while not self._stop.is_set():
                try:
                    conn, _ = server.accept()
                except OSError:
                    return  # closed by release()
                conn.close()
                if self._stop.is_set():
                    return
                on_show()

        self._thread = threading.Thread(target=_loop, name="overlay-show-listener", daemon=True)
        self._thread.start()

    def release(self) -> None:
        self._stop.set()
        if self._server is not None:
            try:
                self._server.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            self._server.close()
            self._server = None
            if self._thread is not None:
                self._thread.join(2.0)
            if self._sock_path is not None:
                try:
                    os.unlink(self._sock_path)
                except FileNotFoundError:
                    pass
        if self._lock_fd is not None:
            os.close(self._lock_fd)  # closing the descriptor drops the flock
            self._lock_fd = None


SingleInstance = _WindowsSingleInstance if sys.platform == "win32" else _PosixSingleInstance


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
