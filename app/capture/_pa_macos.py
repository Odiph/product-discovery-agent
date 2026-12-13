"""PyAudioWPatch's API, the part `app/capture/` uses, over `sounddevice`.

Imported as `pyaudio` through `app/capture/pa_compat.py` on every platform
but Windows. Read that module first.

How devices are listed (one enumeration, snapshotted per `PyAudio()`, like
PortAudio's own list, which is only re-read on a fresh initialise):

- a VIRTUAL device (BlackHole and the like, or the one `PDA_CALL_DEVICE`
  names) appears twice: its input side as a loopback device named
  `<name> [Loopback]`, and its output side as an ordinary output. It is never
  offered as a microphone, so the interviewer side cannot land on it by default;
- every other device appears once, with its own input and output channels.

The interviewee's default (`get_default_wasapi_loopback`) is the device
`PDA_CALL_DEVICE` names when it is set (an error if none matches), otherwise
the first virtual device. There is no "loopback of the default output" on macOS, so this is the
honest equivalent: the device the operator routed the call into.
"""

from __future__ import annotations

import os
import threading
import time
from typing import Any, Optional

import sounddevice as sd

paInt16 = 8  # PortAudio's paInt16 sample-format flag, as PyAudio defines it
paWASAPI = 13  # PortAudio's host-API type id; accepted and ignored here

LOOPBACK_SUFFIX = " [Loopback]"

# Substrings (case-insensitive) of the virtual audio drivers that can carry a
# call's sound into a recording.
VIRTUAL_DEVICE_HINTS = ("blackhole", "loopback audio", "soundflower", "vb-cable", "background music")

# More channels than this are never opened: the capture path mixes down to
# mono anyway, and BlackHole 16ch would otherwise open sixteen.
_MAX_CHANNELS = 2

# sounddevice initialises PortAudio once on import and keeps that reference
# for the life of the process. Dropped here, so the reference count is ours
# alone and a terminate-then-construct (a reload) really re-reads the devices.
if sd._initialized > 0:  # noqa: SLF001 -- no public API for this
    sd._terminate()  # noqa: SLF001


def call_device_hint() -> Optional[str]:
    """The operator's own name for the call-side device, if they set one."""
    value = os.environ.get("PDA_CALL_DEVICE", "").strip()
    return value.casefold() or None


def is_call_device(name: str) -> bool:
    """Whether `name` is the device `PDA_CALL_DEVICE` names."""
    hint = call_device_hint()
    return hint is not None and hint in name.casefold()


def is_virtual(name: str) -> bool:
    """A device that carries the call, never offered as a microphone: the one
    `PDA_CALL_DEVICE` names AND every known virtual driver. Naming one device
    must not turn BlackHole back into a microphone (review, 2026-12-13): both
    streams would then record the call."""
    folded = name.casefold()
    return is_call_device(name) or any(h in folded for h in VIRTUAL_DEVICE_HINTS)


def _entry(index: int, name: str, *, rate: float, ins: int, outs: int, loopback: bool) -> dict:
    return {
        "index": index,
        "name": name,
        "defaultSampleRate": float(rate),
        "maxInputChannels": min(int(ins), _MAX_CHANNELS),
        "maxOutputChannels": min(int(outs), _MAX_CHANNELS),
        "isLoopbackDevice": loopback,
        "hostApi": 0,
    }


def _system_default(kind: str) -> int:
    """PortAudio's index of the system default input or output, -1 if none."""
    try:
        return int(sd.query_devices(kind=kind)["index"])
    except (sd.PortAudioError, ValueError, KeyError):
        return -1


# How much unread input an input stream keeps before dropping the oldest, in
# capture frames (`frames_per_buffer`, one period of the capture loop). The
# loop reads ONE frame per period and does not catch up after a stall
# (`stream.py`, `_pace_frames`), so whatever sits here beyond a frame is how
# late this side runs against the other. Three frames absorb callback jitter;
# the review of 2026-12-13 found that a 5 s buffer could leave one side up to
# 5 s behind for the rest of the call. Without a frame size (never, from the
# capture code) the cap falls back to `_INPUT_BUFFER_FALLBACK_S`.
_INPUT_BUFFER_FRAMES = 3
_INPUT_BUFFER_FALLBACK_S = 1.0


class _Stream:
    """The blocking-stream surface `CaptureStream` and `KeepAliveStream` use.

    Input is NOT PortAudio's blocking mode. On macOS its read buffer is capped
    (measured 2026-12-13: 2048 frames, whatever `blocksize` asks for), and the
    capture loop reads only once a whole frame is available -- so a 100 ms
    frame at a Bluetooth headset's 24 kHz (2400 frames) never fit, and every
    frame came out synthesized silence. The callback fills a buffer of ours
    instead, a few capture frames deep, which behaves like WASAPI's."""

    def __init__(self, stream: Any, *, is_input: bool, frame_bytes: int = 0, rate: int = 0,
                 frames_per_buffer: int = 0) -> None:
        self._stream = stream
        self._is_input = is_input
        self._frame_bytes = frame_bytes
        self._buffer = bytearray()
        limit_frames = (_INPUT_BUFFER_FRAMES * frames_per_buffer if frames_per_buffer > 0
                        else int(_INPUT_BUFFER_FALLBACK_S * rate))
        self._limit = limit_frames * frame_bytes
        self._overflowed = False
        self._lock = threading.Lock()
        stream.start()

    def _on_input(self, indata: Any, frames: int, time_info: Any, status: Any) -> None:
        with self._lock:
            self._buffer += bytes(indata)
            if status.input_overflow:
                self._overflowed = True
            excess = len(self._buffer) - self._limit
            if excess > 0:
                excess += (-excess) % self._frame_bytes  # whole frames only
                del self._buffer[:excess]
                self._overflowed = True

    def get_read_available(self) -> int:
        if not self._is_input:
            return int(self._stream.write_available)
        with self._lock:
            return len(self._buffer) // self._frame_bytes

    def read(self, num_frames: int, exception_on_overflow: bool = True) -> bytes:
        want = num_frames * self._frame_bytes
        deadline = time.monotonic() + 2.0 + num_frames / max(1.0, self._stream.samplerate)
        while True:
            with self._lock:
                if len(self._buffer) >= want:
                    data = bytes(self._buffer[:want])
                    del self._buffer[:want]
                    overflowed, self._overflowed = self._overflowed, False
                    break
            if time.monotonic() > deadline or not self._stream.active:
                raise OSError("Input stream stopped delivering audio")
            time.sleep(0.002)
        if overflowed and exception_on_overflow:
            raise OSError("Input overflowed")
        return data

    def write(self, frames: bytes, num_frames: Optional[int] = None, exception_on_underflow: bool = False) -> None:
        underflowed = self._stream.write(frames)
        if underflowed and exception_on_underflow:
            raise OSError("Output underflowed")

    def is_active(self) -> bool:
        return bool(self._stream.active)

    def stop_stream(self) -> None:
        if not self._stream.stopped:
            self._stream.stop()

    def close(self) -> None:
        self._stream.close()


class PyAudio:
    """One PortAudio session: initialised on construction, ended by
    `terminate()`, like PyAudio's own class."""

    def __init__(self) -> None:
        sd._initialize()  # noqa: SLF001
        self._terminated = False
        self._entries = self._enumerate()

    # -- enumeration -------------------------------------------------------

    def _enumerate(self) -> "list[dict]":
        entries: "list[dict]" = []
        for info in sd.query_devices():
            index = int(info["index"])
            name = str(info["name"])
            rate = info["default_samplerate"]
            ins = int(info["max_input_channels"])
            outs = int(info["max_output_channels"])
            if is_virtual(name):
                if ins > 0:
                    entries.append(_entry(index, name + LOOPBACK_SUFFIX, rate=rate, ins=ins, outs=0, loopback=True))
                if outs > 0:
                    entries.append(_entry(index, name, rate=rate, ins=0, outs=outs, loopback=False))
            else:
                entries.append(_entry(index, name, rate=rate, ins=ins, outs=outs, loopback=False))
        return entries

    def get_host_api_info_by_type(self, _host_api_type: int) -> dict:
        return {"index": 0, "name": "Core Audio", "deviceCount": len(self._entries)}

    def get_device_info_by_host_api_device_index(self, _host_api_index: int, offset: int) -> dict:
        return dict(self._entries[offset])

    def get_device_count(self) -> int:
        return len(self._entries)

    def get_default_wasapi_loopback(self) -> dict:
        loopbacks = [e for e in self._entries if e["isLoopbackDevice"]]
        if call_device_hint() is not None:
            named = [e for e in loopbacks if is_call_device(e["name"][: -len(LOOPBACK_SUFFIX)])]
            if named:
                return dict(named[0])
            raise LookupError(
                f"No input device matches PDA_CALL_DEVICE ({os.environ.get('PDA_CALL_DEVICE', '').strip()!r}). "
                "Check the name in System Settings -> Sound -> Input, or remove the setting to use BlackHole."
            )
        if loopbacks:
            return dict(loopbacks[0])
        raise LookupError(
            "No virtual audio device (such as BlackHole) was found to record the call from. "
            "Install BlackHole 2ch, route the call app's output to a Multi-Output Device that "
            "includes it, or set PDA_CALL_DEVICE to the name of the device that carries the call."
        )

    def get_default_wasapi_device(self, d_in: bool = False, d_out: bool = False) -> dict:
        default_in, default_out = _system_default("input"), _system_default("output")
        if d_out:
            for entry in self._entries:
                if entry["index"] == default_out and entry["maxOutputChannels"] > 0:
                    return dict(entry)
            raise OSError("No default output device")
        # The microphone: the system default input, unless that is the call's
        # virtual device -- then the first real microphone.
        mics = [e for e in self._entries if e["maxInputChannels"] > 0 and not e["isLoopbackDevice"]]
        for entry in mics:
            if entry["index"] == default_in:
                return dict(entry)
        if mics:
            return dict(mics[0])
        raise OSError("No default input device")

    # -- streams -----------------------------------------------------------

    def open(
        self,
        *,
        format: int = paInt16,  # noqa: A002 -- PyAudio's own parameter name
        channels: int,
        rate: int,
        input: bool = False,  # noqa: A002
        output: bool = False,
        input_device_index: Optional[int] = None,
        output_device_index: Optional[int] = None,
        frames_per_buffer: int = 0,
        **_ignored: Any,
    ) -> _Stream:
        if format != paInt16:
            raise ValueError("only paInt16 is supported")
        try:
            if input:
                holder: "list[_Stream]" = []
                raw = sd.RawInputStream(
                    samplerate=rate, channels=channels, dtype="int16",
                    device=input_device_index, blocksize=frames_per_buffer or 0,
                    callback=lambda *a: holder[0]._on_input(*a) if holder else None,
                )
                wrapper = _Stream.__new__(_Stream)
                holder.append(wrapper)
                wrapper.__init__(raw, is_input=True, frame_bytes=2 * channels, rate=rate,
                                 frames_per_buffer=frames_per_buffer)
                return wrapper
            if output:
                raw = sd.RawOutputStream(
                    samplerate=rate, channels=channels, dtype="int16",
                    device=output_device_index, blocksize=frames_per_buffer or 0,
                )
                return _Stream(raw, is_input=False)
        except sd.PortAudioError as exc:
            raise OSError(str(exc)) from exc
        raise ValueError("open() needs input=True or output=True")

    def terminate(self) -> None:
        if not self._terminated:
            self._terminated = True
            sd._terminate()  # noqa: SLF001
