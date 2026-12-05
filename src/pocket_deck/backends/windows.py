import ctypes
import logging
import time
import warnings
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from typing import Any, cast

import psutil

logger = logging.getLogger(__name__)

# --- Windows Media SendInput constants & structures ---

VK_MEDIA_NEXT_TRACK = 0xB0
VK_MEDIA_PREV_TRACK = 0xB1
VK_MEDIA_PLAY_PAUSE = 0xB3
KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002

# --- Windows Keyboard Layout constants & structures ---

WM_INPUTLANGCHANGEREQUEST = 0x0050
LOCALE_SISO639LANGNAME = 0x0059


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", ctypes.c_ushort),
        ("wScan", ctypes.c_ushort),
        ("dwFlags", ctypes.c_ulong),
        ("time", ctypes.c_ulong),
        ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [("ki", _KEYBDINPUT)]


class _INPUT(ctypes.Structure):
    _fields_ = [("type", ctypes.c_ulong), ("union", _INPUT_UNION)]


class _RECT(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_long),
        ("top", ctypes.c_long),
        ("right", ctypes.c_long),
        ("bottom", ctypes.c_long),
    ]


class _GUITHREADINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", ctypes.c_ulong),
        ("flags", ctypes.c_ulong),
        ("hwndActive", ctypes.c_void_p),
        ("hwndFocus", ctypes.c_void_p),
        ("hwndCapture", ctypes.c_void_p),
        ("hwndMenuOwner", ctypes.c_void_p),
        ("hwndMoveSize", ctypes.c_void_p),
        ("hwndCaret", ctypes.c_void_p),
        ("rcCaret", _RECT),
    ]


@contextmanager
def _com_scope() -> Iterator[None]:
    import comtypes as _comtypes

    comtypes: Any = _comtypes
    initialized = False
    try:
        comtypes.CoInitialize()
        initialized = True
    except OSError:
        initialized = False
    try:
        with warnings.catch_warnings():
            warnings.filterwarnings("ignore", category=UserWarning, module="pycaw")
            yield
    finally:
        if initialized:
            comtypes.CoUninitialize()


def _get_endpoint(device: Any) -> Any:
    if hasattr(device, "EndpointVolume"):
        return device.EndpointVolume
    from comtypes import CLSCTX_ALL
    from pycaw.pycaw import IAudioEndpointVolume

    interface = device.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
    return interface.QueryInterface(IAudioEndpointVolume)


class WindowsAudioBackend:
    """Windows Core Audio backend backed by pycaw."""

    def get_state(self) -> dict[str, Any]:
        with _com_scope():
            from pycaw.constants import DEVICE_STATE, EDataFlow
            from pycaw.pycaw import AudioUtilities

            vol_pct = 0
            muted = False
            active_name = "Default Output"
            device_names: list[str] = []

            try:
                speakers = AudioUtilities.GetSpeakers()
                if speakers:
                    active_name = getattr(speakers, "FriendlyName", None) or "Speakers"
                    endpoint = _get_endpoint(speakers)
                    vol_pct = round(float(endpoint.GetMasterVolumeLevelScalar()) * 100)
                    muted = bool(endpoint.GetMute())
            except Exception:
                logger.debug("Failed reading Windows speaker volume state", exc_info=True)

            mic_muted = False
            try:
                mic = AudioUtilities.GetMicrophone()
                if mic:
                    mic_muted = bool(_get_endpoint(mic).GetMute())
            except Exception:
                logger.debug("Failed reading Windows microphone mute state", exc_info=True)

            try:
                devices = AudioUtilities.GetAllDevices(
                    data_flow=EDataFlow.eRender.value,
                    device_state=DEVICE_STATE.ACTIVE.value,
                )
                device_names = [d.FriendlyName for d in devices if getattr(d, "FriendlyName", None)]
            except Exception:
                logger.debug("Failed enumerating Windows audio render devices", exc_info=True)
                device_names = [active_name]

            return {
                "supported": True,
                "volume": vol_pct,
                "muted": muted,
                "mic_muted": mic_muted,
                "output_device": active_name,
                "output_devices": device_names or [active_name],
            }

    def set_volume(self, level: int) -> dict[str, Any]:
        clamped = max(0, min(100, int(level)))
        with _com_scope():
            from pycaw.pycaw import AudioUtilities

            speakers = AudioUtilities.GetSpeakers()
            if speakers:
                endpoint = _get_endpoint(speakers)
                endpoint.SetMasterVolumeLevelScalar(clamped / 100.0, None)
                if clamped > 0 and bool(endpoint.GetMute()):
                    endpoint.SetMute(0, None)
        return self.get_state()

    def step_volume(self, delta: int) -> dict[str, Any]:
        current = int(self.get_state()["volume"])
        return self.set_volume(current + delta)

    def toggle_mute(self) -> dict[str, Any]:
        with _com_scope():
            from pycaw.pycaw import AudioUtilities

            speakers = AudioUtilities.GetSpeakers()
            if speakers:
                endpoint = _get_endpoint(speakers)
                endpoint.SetMute(0 if bool(endpoint.GetMute()) else 1, None)
        return self.get_state()

    def toggle_mic_mute(self) -> dict[str, Any]:
        with _com_scope():
            from pycaw.pycaw import AudioUtilities

            mic = AudioUtilities.GetMicrophone()
            if mic:
                endpoint = _get_endpoint(mic)
                endpoint.SetMute(0 if bool(endpoint.GetMute()) else 1, None)
        return self.get_state()

    def cycle_output_device(self) -> dict[str, Any]:
        with _com_scope():
            from pycaw.constants import DEVICE_STATE, EDataFlow, ERole
            from pycaw.pycaw import AudioUtilities

            devices = [
                d
                for d in AudioUtilities.GetAllDevices(
                    data_flow=EDataFlow.eRender.value,
                    device_state=DEVICE_STATE.ACTIVE.value,
                )
                if getattr(d, "FriendlyName", None) and getattr(d, "id", None)
            ]
            if len(devices) > 1:
                current = AudioUtilities.GetSpeakers()
                current_id = getattr(current, "id", None)
                idx = next((i for i, d in enumerate(devices) if d.id == current_id), -1)
                next_dev = devices[(idx + 1) % len(devices)]
                AudioUtilities.SetDefaultDevice(
                    next_dev.id,
                    roles=[ERole.eConsole, ERole.eMultimedia, ERole.eCommunications],
                )
        return self.get_state()


def _send_media_vk(vk: int) -> None:
    user32: Any = cast(Any, ctypes).windll.user32
    extra = ctypes.c_ulong(0)
    down = _INPUT(
        type=1,
        union=_INPUT_UNION(
            ki=_KEYBDINPUT(
                wVk=vk,
                wScan=0,
                dwFlags=KEYEVENTF_EXTENDEDKEY,
                time=0,
                dwExtraInfo=ctypes.pointer(extra),
            )
        ),
    )
    up = _INPUT(
        type=1,
        union=_INPUT_UNION(
            ki=_KEYBDINPUT(
                wVk=vk,
                wScan=0,
                dwFlags=KEYEVENTF_EXTENDEDKEY | KEYEVENTF_KEYUP,
                time=0,
                dwExtraInfo=ctypes.pointer(extra),
            )
        ),
    )
    user32.SendInput(1, ctypes.byref(down), ctypes.sizeof(_INPUT))
    time.sleep(0.03)
    user32.SendInput(1, ctypes.byref(up), ctypes.sizeof(_INPUT))


class WindowsMediaBackend:
    """Windows System Media Transport Controls (SMTC) backend with SendInput fallback."""

    async def _get_session(self) -> Any:
        from winrt.windows.media.control import (
            GlobalSystemMediaTransportControlsSessionManager as MediaManager,
        )

        manager = await MediaManager.request_async()
        session = manager.get_current_session()
        if session is not None:
            return session
        sessions = manager.get_sessions()
        return sessions[0] if len(sessions) > 0 else None

    async def get_state(self) -> dict[str, Any]:
        try:
            session = await self._get_session()
            if session is None:
                return {
                    "supported": True,
                    "is_playing": False,
                    "status": "idle",
                    "title": "",
                    "has_session": False,
                }

            info = session.get_playback_info()
            status_code = int(info.playback_status) if info else 0
            is_playing = status_code == 4
            status_map = {
                0: "closed",
                1: "opened",
                2: "changing",
                3: "stopped",
                4: "playing",
                5: "paused",
            }
            title = ""
            with suppress(Exception):
                props = await session.try_get_media_properties_async()
                if props and props.title:
                    title = str(props.title).strip()

            return {
                "supported": True,
                "is_playing": is_playing,
                "status": status_map.get(status_code, "idle"),
                "title": title,
                "has_session": True,
            }
        except Exception:
            logger.debug("Failed reading Windows SMTC media state", exc_info=True)
            return {
                "supported": True,
                "is_playing": False,
                "status": "idle",
                "title": "",
                "has_session": False,
            }

    async def toggle_play_pause(self) -> dict[str, Any]:
        handled = False
        with suppress(Exception):
            session = await self._get_session()
            if session is not None:
                info = session.get_playback_info()
                was_playing = bool(info and int(info.playback_status) == 4)
                handled = bool(await session.try_toggle_play_pause_async())
                if not handled:
                    if was_playing:
                        handled = bool(await session.try_pause_async())
                    else:
                        handled = bool(await session.try_play_async())

        if not handled:
            _send_media_vk(VK_MEDIA_PLAY_PAUSE)

        return await self.get_state()

    async def next_track(self) -> dict[str, Any]:
        handled = False
        with suppress(Exception):
            session = await self._get_session()
            if session is not None:
                handled = bool(await session.try_skip_next_async())
        if not handled:
            _send_media_vk(VK_MEDIA_NEXT_TRACK)
        return await self.get_state()

    async def prev_track(self) -> dict[str, Any]:
        handled = False
        with suppress(Exception):
            session = await self._get_session()
            if session is not None:
                handled = bool(await session.try_skip_previous_async())
        if not handled:
            _send_media_vk(VK_MEDIA_PREV_TRACK)
        return await self.get_state()


def _configure_win32_lang_signatures() -> tuple[Any, Any]:
    dll_loader: Any = cast(Any, ctypes).windll
    user32: Any = dll_loader.user32
    kernel32: Any = dll_loader.kernel32

    user32.GetForegroundWindow.argtypes = []
    user32.GetForegroundWindow.restype = ctypes.c_void_p

    user32.GetWindowThreadProcessId.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_ulong),
    ]
    user32.GetWindowThreadProcessId.restype = ctypes.c_ulong

    user32.GetKeyboardLayout.argtypes = [ctypes.c_ulong]
    user32.GetKeyboardLayout.restype = ctypes.c_void_p

    user32.GetKeyboardLayoutList.argtypes = [
        ctypes.c_int,
        ctypes.POINTER(ctypes.c_void_p),
    ]
    user32.GetKeyboardLayoutList.restype = ctypes.c_int

    user32.GetGUIThreadInfo.argtypes = [
        ctypes.c_ulong,
        ctypes.POINTER(_GUITHREADINFO),
    ]
    user32.GetGUIThreadInfo.restype = ctypes.c_int

    user32.PostMessageW.argtypes = [
        ctypes.c_void_p,
        ctypes.c_uint,
        ctypes.c_size_t,
        ctypes.c_void_p,
    ]
    user32.PostMessageW.restype = ctypes.c_int

    kernel32.GetLocaleInfoW.argtypes = [
        ctypes.c_ulong,
        ctypes.c_ulong,
        ctypes.c_wchar_p,
        ctypes.c_int,
    ]
    kernel32.GetLocaleInfoW.restype = ctypes.c_int

    return user32, kernel32


def _lang_id_to_iso(lang_id: int) -> str:
    _, kernel32 = _configure_win32_lang_signatures()
    buf = ctypes.create_unicode_buffer(16)
    length = int(kernel32.GetLocaleInfoW(lang_id & 0xFFFF, LOCALE_SISO639LANGNAME, buf, 16))
    code = str(buf.value).strip().upper() if length > 0 else ""
    return code if code else f"{lang_id & 0xFFFF:04X}"


class WindowsLanguageBackend:
    """Windows 64-bit HKL keyboard layout inspector and switcher."""

    def _get_win_layouts(self) -> tuple[list[tuple[int, str]], int, int]:
        user32, _ = _configure_win32_lang_signatures()
        fg_hwnd = int(user32.GetForegroundWindow() or 0)
        thread_id = int(user32.GetWindowThreadProcessId(fg_hwnd, None)) if fg_hwnd else 0
        active_hkl = int(user32.GetKeyboardLayout(thread_id) or 0)

        count = int(user32.GetKeyboardLayoutList(0, None))
        if count <= 0:
            return [(active_hkl, _lang_id_to_iso(active_hkl))], active_hkl, fg_hwnd

        arr_type = ctypes.c_void_p * count
        hkls = arr_type()
        user32.GetKeyboardLayoutList(count, hkls)

        layouts: list[tuple[int, str]] = []
        seen_codes: set[str] = set()
        for raw_hkl in hkls:
            if raw_hkl is None:
                continue
            hkl_val = int(raw_hkl)
            code = _lang_id_to_iso(hkl_val)
            if code not in seen_codes:
                seen_codes.add(code)
                layouts.append((hkl_val, code))

        if not layouts:
            layouts.append((active_hkl, _lang_id_to_iso(active_hkl)))
        return layouts, active_hkl, fg_hwnd

    def _post_win_layout(self, fg_hwnd: int, target_hkl: int) -> None:
        user32, _ = _configure_win32_lang_signatures()
        targets: list[int] = []

        if fg_hwnd:
            thread_id = int(user32.GetWindowThreadProcessId(fg_hwnd, None))
            info = _GUITHREADINFO(cbSize=ctypes.sizeof(_GUITHREADINFO))
            if user32.GetGUIThreadInfo(thread_id, ctypes.byref(info)):
                focus_hwnd = int(info.hwndFocus or info.hwndActive or 0)
                if focus_hwnd:
                    targets.append(focus_hwnd)
            if fg_hwnd not in targets:
                targets.append(fg_hwnd)

        for hwnd in targets:
            user32.PostMessageW(hwnd, WM_INPUTLANGCHANGEREQUEST, 0, target_hkl)

        if targets:
            time.sleep(0.04)

    def get_state(self) -> dict[str, Any]:
        try:
            layouts, active_hkl, _ = self._get_win_layouts()
            current_code = _lang_id_to_iso(active_hkl)
            codes = [code for _, code in layouts]
            if current_code not in codes:
                codes.insert(0, current_code)
            return {
                "supported": True,
                "current": current_code,
                "layouts": codes,
            }
        except Exception:
            logger.debug("Failed reading Windows keyboard layouts", exc_info=True)
            return {"supported": True, "current": "", "layouts": []}

    def cycle_language(self) -> dict[str, Any]:
        try:
            layouts, active_hkl, fg_hwnd = self._get_win_layouts()
            if len(layouts) <= 1:
                return self.get_state()

            current_code = _lang_id_to_iso(active_hkl)
            codes = [code for _, code in layouts]
            idx = codes.index(current_code) if current_code in codes else 0
            next_hkl, next_code = layouts[(idx + 1) % len(layouts)]
            self._post_win_layout(fg_hwnd, next_hkl)
            return {"supported": True, "current": next_code, "layouts": codes}
        except Exception:
            logger.warning("Failed cycling Windows keyboard layout", exc_info=True)
            return self.get_state()

    def set_language(self, target_code: str) -> dict[str, Any]:
        wanted = target_code.strip().upper()
        if not wanted:
            return self.get_state()

        try:
            layouts, active_hkl, fg_hwnd = self._get_win_layouts()
            codes = [code for _, code in layouts]
            if _lang_id_to_iso(active_hkl) == wanted:
                return {"supported": True, "current": wanted, "layouts": codes}

            for hkl_val, code in layouts:
                if code == wanted:
                    self._post_win_layout(fg_hwnd, hkl_val)
                    return {"supported": True, "current": wanted, "layouts": codes}
            return {"supported": True, "current": _lang_id_to_iso(active_hkl), "layouts": codes}
        except Exception:
            logger.warning("Failed setting Windows keyboard layout to %s", wanted, exc_info=True)
            return self.get_state()


class WindowsContextMonitor:
    """Tracks foreground Windows application context and live CPU/RAM utilization."""

    supports_foreground: bool = True

    def __init__(self) -> None:
        psutil.cpu_percent(interval=None)

    def get_telemetry(self) -> dict[str, int]:
        cpu = round(float(psutil.cpu_percent(interval=None)))
        ram = round(float(psutil.virtual_memory().percent))
        return {
            "cpu_percent": max(0, min(100, cpu)),
            "ram_percent": max(0, min(100, ram)),
        }

    def get_foreground_app(self) -> dict[str, str]:
        try:
            user32: Any = cast(Any, ctypes).windll.user32
            hwnd: int = int(user32.GetForegroundWindow())
            if not hwnd:
                return {"process": "", "title": ""}

            length: int = int(user32.GetWindowTextLengthW(hwnd))
            title = ""
            if length > 0:
                buf = ctypes.create_unicode_buffer(length + 1)
                user32.GetWindowTextW(hwnd, buf, length + 1)
                title = str(buf.value).strip()

            pid = ctypes.c_ulong(0)
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            proc_name = ""
            if pid.value:
                proc_name = psutil.Process(int(pid.value)).name().lower()

            return {"process": proc_name, "title": title}
        except Exception:
            logger.debug("Failed reading Windows foreground window", exc_info=True)
            return {"process": "", "title": ""}
