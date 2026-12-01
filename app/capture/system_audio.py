"""The seam over Windows Core Audio: what the SYSTEM says about recording
devices, as plain data.

PortAudio only lists devices (and not even those after it starts); it cannot
say which microphone Windows calls the default for communications, which
endpoints are Bluetooth hands-free, which app holds an audio session on which
endpoint, or when any of that changes. Core Audio can. This module is the only
place that talks to it, behind a small Protocol, so the rules and the follower
built on top (later tasks) are tested against `FakeSystemAudio` with no COM and
no hardware.

`pycaw` and `comtypes` are imported inside `open_system_audio` so this module
imports on any machine, and every failure to bring them up becomes
`SystemAudioUnavailable` -- callers degrade to "no live following", never to a
crash at import time.

How `Endpoint.container_id` is resolved (Windows exposes it unevenly; the
ladder, in order):
  1. PKEY_Device_ContainerId {8c7ed206-...},2 read straight from the endpoint's
     IPropertyStore. pycaw's own wrapper returns None for this VT_CLSID value,
     so the PROPVARIANT is decoded here. The nil GUID and Windows' all-ones built-in-device sentinel
     (seen on this machine) count as "absent".
  2. Otherwise the endpoint's parent-device value {B3F8FA53-...},2 (the device
     instance id), reduced to its device part: a Bluetooth headset's
     BLUETOOTHDEVICE_<address> (so its stereo and hands-free endpoints share
     it), else the last path segment. Lower-cased.
  3. Otherwise None. Later rules cannot apply the headset clash to such an
     endpoint; that is accepted.
Only built-in Realtek endpoints were attached when this was written, so the
Bluetooth outcome of rungs 1-2 is NOT proven on real hardware.

`hands_free` is True when BTHHFENUM appears in the parent-device value or in
the enumerator-name value {A45C254E-...},24 (endpoint property stores do not
carry DEVPKEY_Device_InstanceId).
"""

from __future__ import annotations

import ctypes
import logging
import re
import threading
from dataclasses import dataclass
from typing import Callable, Literal, Mapping, Optional, Protocol

logger = logging.getLogger(__name__)

Flow = Literal["render", "capture"]

_FRIENDLY_NAME = "{A45C254E-DF1C-4EFD-8020-67D146A850E0} 14"
_ENUMERATOR_NAME = "{A45C254E-DF1C-4EFD-8020-67D146A850E0} 24"
_PARENT_INSTANCE = "{B3F8FA53-0004-438E-9003-51A46E139BFC} 2"
_CONTAINER_ID_GUID = "{8c7ed206-3f8a-4827-b3ab-ae9e1faefc6c}"
# Windows reports these for "no real container": the nil GUID, and the
# all-ones sentinel it gives built-in (non-removable) devices.
_NO_CONTAINER = frozenset({"{00000000-0000-0000-0000-000000000000}",
                           "{00000000-0000-0000-ffff-ffffffffffff}"})
_E_RENDER, _E_CAPTURE = 0, 1
_ROLE_CONSOLE, _ROLE_COMMUNICATIONS = 0, 2
_STATE_ACTIVE = 1
_SESSION_ACTIVE = 1
_VT_CLSID = 72
_RPC_E_CHANGED_MODE = 0x80010106
_BT_ADDRESS = re.compile(r"BLUETOOTHDEVICE_([0-9A-F]{12})", re.IGNORECASE)
_READY_TIMEOUT_S = 5.0


class SystemAudioUnavailable(Exception):
    """Core Audio cannot be used here (no pycaw/comtypes, or COM failed)."""


@dataclass(frozen=True)
class Endpoint:
    id: str
    name: str            # friendly name, as PortAudio's WASAPI device shows it
    flow: Flow
    container_id: Optional[str]
    hands_free: bool     # Bluetooth HFP endpoint


@dataclass(frozen=True)
class SystemSnapshot:
    endpoints: tuple[Endpoint, ...]          # active endpoints only
    default_comms_capture: Optional[str]     # endpoint ids
    default_console_capture: Optional[str]
    default_console_render: Optional[str]
    sessions: Mapping[str, frozenset[str]]   # endpoint id -> lower-case process names with an active session

    def endpoint(self, endpoint_id: str) -> Optional[Endpoint]:
        for candidate in self.endpoints:
            if candidate.id == endpoint_id:
                return candidate
        return None


class SystemAudio(Protocol):
    def start(self, on_change: Callable[[], None]) -> None:
        """Begin notifying. on_change runs on a COM thread: it must only signal."""

    def stop(self) -> None: ...

    def snapshot(self) -> SystemSnapshot:
        """Raises SystemAudioUnavailable when the device list cannot be read
        at all; individual unreadable endpoints are skipped, not raised."""

    def peak(self, endpoint_id: str) -> Optional[float]:
        """0.0-1.0 linear, None if unreadable."""

    def is_muted(self, endpoint_id: str) -> Optional[bool]: ...


def _init_com() -> bool:
    """CoInitializeEx (multithreaded) on this thread. Returns True when this
    call owns an initialisation that must be balanced by CoUninitialize; False
    when the thread was already initialised the other way (RPC_E_CHANGED_MODE),
    which is left alone. Any other failure is SystemAudioUnavailable."""
    hr = ctypes.windll.ole32.CoInitializeEx(None, 0) & 0xFFFFFFFF
    if hr in (0, 1):
        return True
    if hr != _RPC_E_CHANGED_MODE:
        raise SystemAudioUnavailable(f"CoInitializeEx failed: {hr:#x}")
    return False


_thread_state = threading.local()


def _ensure_com() -> None:
    """COM initialised once on the CALLING thread, and never uninitialised.

    Un-initialising per call would let a COM pointer be released after its
    apartment is gone (undefined behaviour). On the error path a traceback
    keeps every frame's pointers alive past any cleanup we run, so no amount of
    careful scoping removes that. Leaving the apartment up for the life of the
    caller's thread means release order stops mattering, on success or error.
    The cost is one initialisation per thread that reads, freed with the thread."""
    if getattr(_thread_state, "ready", False):
        return
    _init_com()
    _thread_state.ready = True


def _reduce_instance_id(instance_id: str) -> Optional[str]:
    """The device part of a parent-device instance id (ladder rung 2)."""
    match = _BT_ADDRESS.search(instance_id)
    if match:
        return "bt:" + match.group(1).lower()
    last = instance_id.replace("/", "\\").rstrip("\\").split("\\")[-1].strip().lower()
    return last or None


def _read_container_guid(store, comtypes_mod, structs) -> Optional[str]:
    """PKEY_Device_ContainerId decoded from the PROPVARIANT (rung 1)."""
    key = structs.PROPERTYKEY(comtypes_mod.GUID(_CONTAINER_ID_GUID), 2)
    value = store.GetValue(key)
    try:
        if value.vt != _VT_CLSID:
            return None
        # A VT_CLSID PROPVARIANT holds a POINTER to the GUID; pycaw's union
        # declares the GUID inline, so read the pointer from its first bytes.
        address = ctypes.c_void_p.from_address(ctypes.addressof(value.union)).value
        if not address:
            return None
        text = str(comtypes_mod.GUID.from_address(address)).lower()
    finally:
        value.clear()
    return None if text in _NO_CONTAINER else text


class PycawSystemAudio:
    """SystemAudio over pycaw/comtypes. Calls may come from any thread; each
    initialises COM for itself. Notifications are registered on one thread this
    object owns, which also owns that thread's COM lifetime."""

    def __init__(self, comtypes_mod, pycaw_api, pycaw_utils, pycaw_constants, structs, psutil_mod):
        self._ct = comtypes_mod
        self._api = pycaw_api
        self._utils = pycaw_utils
        self._constants = pycaw_constants
        self._structs = structs
        self._psutil = psutil_mod
        self._thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()

    # -- notifications ---------------------------------------------------

    def start(self, on_change: Callable[[], None]) -> None:
        if self._thread is not None:
            return
        ready = threading.Event()
        failure: list[str] = []
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._notify_loop, args=(on_change, ready, failure),
            name="system-audio-notify", daemon=True)
        self._thread.start()
        if not ready.wait(_READY_TIMEOUT_S) or failure:
            self.stop()
            raise SystemAudioUnavailable(
                f"could not register for device notifications: {failure[0] if failure else 'timed out'}")

    def stop(self) -> None:
        thread, self._thread = self._thread, None
        self._stop_event.set()
        if thread is not None:
            thread.join(timeout=_READY_TIMEOUT_S)

    def _notify_loop(self, on_change, ready, failure) -> None:
        """The owned thread controls its own COM lifetime, so it does balance
        its init: the work (and every COM pointer it makes) lives in
        _watch_devices' frame, which has returned -- with only a message, never
        an exception and its traceback -- before CoUninitialize."""
        try:
            owned = _init_com()
        except SystemAudioUnavailable as exc:
            failure.append(str(exc))
            ready.set()
            return
        try:
            problem = self._watch_devices(on_change, ready)
            if problem:
                failure.append(problem)
                ready.set()
        finally:
            if owned:
                ctypes.windll.ole32.CoUninitialize()

    def _watch_devices(self, on_change, ready) -> Optional[str]:
        try:
            enumerator = self._enumerator()
            client = self._make_client(on_change)
            enumerator.RegisterEndpointNotificationCallback(client)
            ready.set()
            self._stop_event.wait()
            try:
                enumerator.UnregisterEndpointNotificationCallback(client)
            except Exception:
                logger.warning("could not unregister the device notification client", exc_info=False)
            return None
        except BaseException as exc:  # reported to start(); the thread must not die silently
            return f"{type(exc).__name__}: {exc}"

    def _make_client(self, on_change):
        def signal() -> int:
            try:
                on_change()
            except Exception:
                logger.exception("device change callback raised")
            return 0

        class _Client(self._ct.COMObject):
            _com_interfaces_ = [self._api.IMMNotificationClient]

            def OnDeviceStateChanged(self, device_id, new_state):
                return signal()

            def OnDeviceAdded(self, device_id):
                return signal()

            def OnDeviceRemoved(self, device_id):
                return signal()

            def OnDefaultDeviceChanged(self, flow, role, device_id):
                return signal()

            def OnPropertyValueChanged(self, device_id, key):
                return signal()

        return _Client()

    # -- reads -------------------------------------------------------------

    def _enumerator(self):
        return self._ct.CoCreateInstance(
            self._constants.CLSID_MMDeviceEnumerator, self._api.IMMDeviceEnumerator,
            self._ct.CLSCTX_INPROC_SERVER)

    def snapshot(self) -> SystemSnapshot:
        """Raises SystemAudioUnavailable if the device list itself cannot be
        read; an endpoint that cannot be read is skipped and logged. COM is
        initialised once per calling thread and left up (see _ensure_com)."""
        _ensure_com()
        return self._read_snapshot()

    def _read_snapshot(self) -> SystemSnapshot:
        endpoints: list[Endpoint] = []
        sessions: dict[str, frozenset[str]] = {}
        try:
            for flow_code, flow in ((_E_RENDER, "render"), (_E_CAPTURE, "capture")):
                for device in self._utils.AudioUtilities.GetAllDevices(
                        data_flow=flow_code, device_state=_STATE_ACTIVE):
                    try:
                        endpoint = self._endpoint(device, flow)
                        names = self._active_process_names(device)
                    except Exception:
                        logger.warning("skipping an endpoint that could not be read", exc_info=True)
                        continue
                    endpoints.append(endpoint)
                    if names:
                        sessions[endpoint.id] = names
            enumerator = self._enumerator()
            return SystemSnapshot(
                endpoints=tuple(endpoints),
                default_comms_capture=self._default_id(enumerator, _E_CAPTURE, _ROLE_COMMUNICATIONS),
                default_console_capture=self._default_id(enumerator, _E_CAPTURE, _ROLE_CONSOLE),
                default_console_render=self._default_id(enumerator, _E_RENDER, _ROLE_CONSOLE),
                sessions=sessions)
        except SystemAudioUnavailable:
            raise
        except Exception as exc:
            raise SystemAudioUnavailable(f"could not read the system's audio devices: {exc}") from exc

    @staticmethod
    def _default_id(enumerator, flow: int, role: int) -> Optional[str]:
        try:
            return enumerator.GetDefaultAudioEndpoint(flow, role).GetId()
        except Exception:  # no default for that flow/role
            return None

    def _endpoint(self, device, flow: Flow) -> Endpoint:
        props = device.properties
        name = props.get(_FRIENDLY_NAME) or device.FriendlyName or device.id
        parent = props.get(_PARENT_INSTANCE)
        hands_free = any("BTHHFENUM" in str(props.get(key) or "").upper()
                         for key in (_PARENT_INSTANCE, _ENUMERATOR_NAME))
        return Endpoint(id=device.id, name=str(name), flow=flow,
                        container_id=self._container_id(device, parent), hands_free=hands_free)

    def _container_id(self, device, parent) -> Optional[str]:
        try:
            store = device._dev.OpenPropertyStore(0)
            found = _read_container_guid(store, self._ct, self._structs)
            if found:
                return found
        except Exception:
            logger.debug("container id not readable for %s", device.id, exc_info=True)
        return _reduce_instance_id(str(parent)) if parent else None

    def _active_process_names(self, device) -> frozenset[str]:
        names: set[str] = set()
        try:
            enum = device.AudioSessionManager.GetSessionEnumerator()
            for index in range(enum.GetCount()):
                control = enum.GetSession(index).QueryInterface(self._api.IAudioSessionControl2)
                if control.GetState() != _SESSION_ACTIVE or control.GetProcessId() == 0:
                    continue
                try:
                    names.add(self._psutil.Process(control.GetProcessId()).name().lower())
                except Exception:  # process already gone
                    continue
        except Exception:
            logger.debug("sessions not readable for %s", device.id, exc_info=True)
        return frozenset(names)

    def _activate(self, endpoint_id: str, interface):
        device = self._enumerator().GetDevice(endpoint_id)
        return device.Activate(interface._iid_, self._ct.CLSCTX_ALL, None).QueryInterface(interface)

    def peak(self, endpoint_id: str) -> Optional[float]:
        try:
            _ensure_com()
            return self._read_peak(endpoint_id)
        except Exception:
            return None

    def _read_peak(self, endpoint_id: str) -> float:
        return float(self._activate(endpoint_id, self._api.IAudioMeterInformation).GetPeakValue())

    def is_muted(self, endpoint_id: str) -> Optional[bool]:
        try:
            _ensure_com()
            return self._read_muted(endpoint_id)
        except Exception:
            return None

    def _read_muted(self, endpoint_id: str) -> bool:
        return bool(self._activate(endpoint_id, self._api.IAudioEndpointVolume).GetMute())


def open_system_audio() -> SystemAudio:
    """The real SystemAudio, or SystemAudioUnavailable. Never ImportError/OSError."""
    try:
        import comtypes
        import psutil
        from pycaw import constants, pycaw, utils
        from pycaw.api.mmdeviceapi.depend import structures
        _ensure_com()
    except SystemAudioUnavailable:
        raise
    except Exception as exc:  # incl. COMError from pycaw's import-time typelib work
        raise SystemAudioUnavailable(f"Windows Core Audio is not usable here: {exc}") from exc
    return PycawSystemAudio(comtypes, pycaw, utils, constants, structures, psutil)
