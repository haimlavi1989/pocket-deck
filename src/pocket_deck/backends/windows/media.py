import asyncio
import ctypes
import logging
import time
from contextlib import suppress
from typing import Any, cast

from pocket_deck.state import MediaState, MediaStatus

logger = logging.getLogger(__name__)

VK_MEDIA_NEXT_TRACK = 0xB0
VK_MEDIA_PREV_TRACK = 0xB1
VK_MEDIA_PLAY_PAUSE = 0xB3
KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002

_SMTC_STATUS_MAP: dict[int, MediaStatus] = {
    0: "closed",
    1: "opened",
    2: "changing",
    3: "stopped",
    4: "playing",
    5: "paused",
}


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", ctypes.c_ushort),
        ("wScan", ctypes.c_ushort),
        ("dwFlags", ctypes.c_ulong),
        ("time", ctypes.c_ulong),
        ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
    ]


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", ctypes.c_long),
        ("dy", ctypes.c_long),
        ("mouseData", ctypes.c_ulong),
        ("dwFlags", ctypes.c_ulong),
        ("time", ctypes.c_ulong),
        ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [("mi", _MOUSEINPUT), ("ki", _KEYBDINPUT)]


class _INPUT(ctypes.Structure):
    _fields_ = [("type", ctypes.c_ulong), ("union", _INPUT_UNION)]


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
    kernel32 = getattr(cast(Any, ctypes).windll, "kernel32", None)
    sent_down = int(user32.SendInput(1, ctypes.byref(down), ctypes.sizeof(_INPUT)))
    if sent_down != 1:
        err = int(kernel32.GetLastError()) if kernel32 is not None else 0
        logger.warning("SendInput(down) failed for vk=0x%X (sent=%s, err=%s)", vk, sent_down, err)
    time.sleep(0.03)
    sent_up = int(user32.SendInput(1, ctypes.byref(up), ctypes.sizeof(_INPUT)))
    if sent_up != 1:
        err = int(kernel32.GetLastError()) if kernel32 is not None else 0
        logger.warning("SendInput(up) failed for vk=0x%X (sent=%s, err=%s)", vk, sent_up, err)


def _is_audio_playing_fallback() -> bool:
    """Detect active system audio via pycaw when Windows SMTC has no session."""
    try:
        from comtypes import CLSCTX_ALL
        from pycaw.pycaw import AudioUtilities, IAudioMeterInformation

        from pocket_deck.backends.windows.audio import _com_scope

        with _com_scope():
            dev: Any = None
            raw_dev: Any = None
            iface: Any = None
            meter: Any = None
            try:
                dev = AudioUtilities.GetSpeakers()
                if dev is None:
                    return False
                raw_dev = getattr(dev, "_dev", dev)
                iface = raw_dev.Activate(IAudioMeterInformation._iid_, CLSCTX_ALL, None)
                meter = iface.QueryInterface(IAudioMeterInformation)
                return float(meter.GetPeakValue()) > 0.001
            finally:
                del meter, iface, raw_dev, dev
    except Exception:
        logger.debug("Failed reading pycaw audio peak fallback", exc_info=True)
        return False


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

    async def get_state(self) -> MediaState:
        try:
            session = await self._get_session()
            if session is None:
                return await self._fallback_state()

            info = session.get_playback_info()
            status_code = int(info.playback_status) if info else 0
            is_playing = status_code == 4
            title = ""
            with suppress(Exception):
                props = await session.try_get_media_properties_async()
                if props and props.title:
                    title = str(props.title).strip()

            return MediaState(
                supported=True,
                is_playing=is_playing,
                status=_SMTC_STATUS_MAP.get(status_code, "idle"),
                title=title,
                has_session=True,
            )
        except Exception:
            logger.debug("Failed reading Windows SMTC media state", exc_info=True)
            return await self._fallback_state()

    async def _fallback_state(self) -> MediaState:
        if await asyncio.to_thread(_is_audio_playing_fallback):
            return MediaState(
                supported=True,
                is_playing=True,
                status="playing",
                has_session=False,
            )
        return MediaState(supported=True, status="idle")

    async def toggle_play_pause(self) -> MediaState:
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
            await asyncio.to_thread(_send_media_vk, VK_MEDIA_PLAY_PAUSE)
            await asyncio.sleep(0.15)

        return await self.get_state()

    async def next_track(self) -> MediaState:
        handled = False
        with suppress(Exception):
            session = await self._get_session()
            if session is not None:
                handled = bool(await session.try_skip_next_async())
        if not handled:
            await asyncio.to_thread(_send_media_vk, VK_MEDIA_NEXT_TRACK)
        return await self.get_state()

    async def prev_track(self) -> MediaState:
        handled = False
        with suppress(Exception):
            session = await self._get_session()
            if session is not None:
                handled = bool(await session.try_skip_previous_async())
        if not handled:
            await asyncio.to_thread(_send_media_vk, VK_MEDIA_PREV_TRACK)
        return await self.get_state()
