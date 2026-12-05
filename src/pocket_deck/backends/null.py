from typing import Any

import psutil


class NullAudioBackend:
    """Honest no-op audio backend for platforms without native audio control."""

    def get_state(self) -> dict[str, Any]:
        return {
            "volume": 0,
            "muted": False,
            "mic_muted": False,
            "output_device": "",
            "output_devices": [],
        }

    def set_volume(self, level: int) -> dict[str, Any]:
        del level
        return self.get_state()

    def step_volume(self, delta: int) -> dict[str, Any]:
        del delta
        return self.get_state()

    def toggle_mute(self) -> dict[str, Any]:
        return self.get_state()

    def toggle_mic_mute(self) -> dict[str, Any]:
        return self.get_state()

    def cycle_output_device(self) -> dict[str, Any]:
        return self.get_state()


class NullMediaBackend:
    """Honest no-op media backend for platforms without SMTC integration."""

    async def get_state(self) -> dict[str, Any]:
        return {
            "is_playing": False,
            "status": "unavailable",
            "title": "",
            "has_session": False,
        }

    async def toggle_play_pause(self) -> dict[str, Any]:
        return await self.get_state()

    async def next_track(self) -> dict[str, Any]:
        return await self.get_state()

    async def prev_track(self) -> dict[str, Any]:
        return await self.get_state()


class NullLanguageBackend:
    """Honest no-op keyboard layout backend for unsupported platforms."""

    def get_state(self) -> dict[str, Any]:
        return {
            "current": "",
            "layouts": [],
        }

    def cycle_language(self) -> dict[str, Any]:
        return self.get_state()

    def set_language(self, target_code: str) -> dict[str, Any]:
        del target_code
        return self.get_state()


class NullContextMonitor:
    """Cross-platform psutil telemetry with no-op foreground window detection."""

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
