import ctypes
import logging
import platform
import time
from contextlib import suppress
from typing import Any, cast

logger = logging.getLogger(__name__)

IS_WINDOWS = platform.system().lower() == "windows"
VK_MEDIA_NEXT_TRACK = 0xB0
VK_MEDIA_PREV_TRACK = 0xB1
VK_MEDIA_PLAY_PAUSE = 0xB3
KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002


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


def _send_media_vk(vk: int) -> None:
    if not IS_WINDOWS:
        return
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


class MediaController:
    """Windows System Media Transport Controls (SMTC) controller with SendInput fallback."""

    def __init__(self) -> None:
        self._fallback_playing = False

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
        if not IS_WINDOWS:
            return {
                "is_playing": self._fallback_playing,
                "status": "playing" if self._fallback_playing else "paused",
                "title": "",
                "has_session": False,
            }

        try:
            session = await self._get_session()
            if session is None:
                return {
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
                "is_playing": is_playing,
                "status": status_map.get(status_code, "idle"),
                "title": title,
                "has_session": True,
            }
        except Exception:
            logger.debug("...", exc_info=True)
            return {
                "is_playing": self._fallback_playing,
                "status": "playing" if self._fallback_playing else "paused",
                "title": "",
                "has_session": False,
            }

    async def toggle_play_pause(self) -> dict[str, Any]:
        if not IS_WINDOWS:
            self._fallback_playing = not self._fallback_playing
            return await self.get_state()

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
            self._fallback_playing = not self._fallback_playing

        return await self.get_state()

    async def next_track(self) -> dict[str, Any]:
        handled = False
        if IS_WINDOWS:
            with suppress(Exception):
                session = await self._get_session()
                if session is not None:
                    handled = bool(await session.try_skip_next_async())
        if not handled:
            _send_media_vk(VK_MEDIA_NEXT_TRACK)
        return await self.get_state()

    async def prev_track(self) -> dict[str, Any]:
        handled = False
        if IS_WINDOWS:
            with suppress(Exception):
                session = await self._get_session()
                if session is not None:
                    handled = bool(await session.try_skip_previous_async())
        if not handled:
            _send_media_vk(VK_MEDIA_PREV_TRACK)
        return await self.get_state()
