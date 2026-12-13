"""The PortAudio module the rest of `app/` imports as `pyaudio`.

On Windows this is PyAudioWPatch, unchanged: WASAPI loopback records whatever
the default output device plays, which is how the interviewee side is heard.

macOS has no loopback of its own. The call's sound is recorded from a virtual
audio device instead (BlackHole, Rogue Amoeba's Loopback, ...): the operator
sends the call app's output there through a Multi-Output Device (docs/GUIDE.md,
"macOS"). `app/capture/_pa_macos.py` wraps `sounddevice` in the small part of
the PyAudioWPatch API that `app/capture/` uses, so the capture code, which
already works by role and never by index, runs unchanged on both.
"""

from __future__ import annotations

import sys

IS_WINDOWS = sys.platform == "win32"

if IS_WINDOWS:  # pragma: no cover -- exercised on Windows only
    import pyaudiowpatch as pyaudio  # noqa: F401 -- re-exported
else:
    from app.capture import _pa_macos as pyaudio  # noqa: F401 -- re-exported

__all__ = ["pyaudio", "IS_WINDOWS"]
