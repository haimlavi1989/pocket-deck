from typing import Any

import psutil

from pocket_deck.backends.protocols import UnsupportedPlatformError


class NullAudioBackend:
    """Honest unsupported audio backend for non-Windows hosts."""

    def get_state(self) -> dict[str, Any]:
        return {
            "supported": False,
            "volume": 0,
            "muted": False,
            "mic_muted": False,
            "output_device": "",
            "output_devices": [],
        }

    def set_volume(self, level: int) -> dict[str, Any]:
        del level
        raise UnsupportedPlatformError("Audio volume control is not supported on this platform")

    def step_volume(self, delta: int) -> dict[str, Any]:
        del delta
        raise UnsupportedPlatformError("Audio volume control is not supported on this platform")

    def toggle_mute(self) -> dict[str, Any]:
        raise UnsupportedPlatformError("Audio mute control is not supported on this platform")

    def toggle_mic_mute(self) -> dict[str, Any]:
        raise UnsupportedPlatformError("Microphone mute control is not supported on this platform")

    def cycle_output_device(self) -> dict[str, Any]:
        raise UnsupportedPlatformError("Audio output switching is not supported on this platform")


class NullMediaBackend:
    """Honest unsupported media backend for hosts without SMTC integration."""

    async def get_state(self) -> dict[str, Any]:
        return {
            "supported": False,
            "is_playing": False,
            "status": "unavailable",
            "title": "",
            "has_session": False,
        }

    async def toggle_play_pause(self) -> dict[str, Any]:
        raise UnsupportedPlatformError("Media transport control is not supported on this platform")

    async def next_track(self) -> dict[str, Any]:
        raise UnsupportedPlatformError("Media transport control is not supported on this platform")

    async def prev_track(self) -> dict[str, Any]:
        raise UnsupportedPlatformError("Media transport control is not supported on this platform")


class NullLanguageBackend:
    """Honest unsupported keyboard layout backend for non-Windows hosts."""

    def get_state(self) -> dict[str, Any]:
        return {
            "supported": False,
            "current": "",
            "layouts": [],
        }

    def cycle_language(self) -> dict[str, Any]:
        raise UnsupportedPlatformError(
            "Keyboard layout switching is not supported on this platform"
        )

    def set_language(self, target_code: str) -> dict[str, Any]:
        del target_code
        raise UnsupportedPlatformError(
            "Keyboard layout switching is not supported on this platform"
        )


class NullContextMonitor:
    """Cross-platform psutil telemetry with foreground window detection marked unsupported."""

    supports_foreground: bool = False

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
        return {"process": "", "title": ""}
