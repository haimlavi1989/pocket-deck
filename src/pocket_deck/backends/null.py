import psutil

from pocket_deck.backends.protocols import UnsupportedPlatformError
from pocket_deck.models import (
    AudioState,
    ForegroundApp,
    LanguageState,
    MediaState,
    TelemetryState,
)


class NullAudioBackend:
    """Honest unsupported audio backend for non-Windows hosts."""

    def get_state(self) -> AudioState:
        return AudioState(supported=False)

    def set_volume(self, level: int) -> AudioState:
        del level
        raise UnsupportedPlatformError("Audio volume control is not supported on this platform")

    def step_volume(self, delta: int) -> AudioState:
        del delta
        raise UnsupportedPlatformError("Audio volume control is not supported on this platform")

    def toggle_mute(self) -> AudioState:
        raise UnsupportedPlatformError("Audio mute control is not supported on this platform")

    def toggle_mic_mute(self) -> AudioState:
        raise UnsupportedPlatformError("Microphone mute control is not supported on this platform")

    def cycle_output_device(self) -> AudioState:
        raise UnsupportedPlatformError("Audio output switching is not supported on this platform")


class NullMediaBackend:
    """Honest unsupported media backend for hosts without SMTC integration."""

    async def get_state(self) -> MediaState:
        return MediaState(supported=False, status="unavailable")

    async def toggle_play_pause(self) -> MediaState:
        raise UnsupportedPlatformError("Media transport control is not supported on this platform")

    async def next_track(self) -> MediaState:
        raise UnsupportedPlatformError("Media transport control is not supported on this platform")

    async def prev_track(self) -> MediaState:
        raise UnsupportedPlatformError("Media transport control is not supported on this platform")


class NullLanguageBackend:
    """Honest unsupported keyboard layout backend for non-Windows hosts."""

    def get_state(self) -> LanguageState:
        return LanguageState(supported=False)

    def cycle_language(self) -> LanguageState:
        raise UnsupportedPlatformError(
            "Keyboard layout switching is not supported on this platform"
        )

    def set_language(self, target_code: str) -> LanguageState:
        del target_code
        raise UnsupportedPlatformError(
            "Keyboard layout switching is not supported on this platform"
        )


class NullContextMonitor:
    """Cross-platform psutil telemetry with foreground window detection marked unsupported."""

    supports_foreground: bool = False

    def __init__(self) -> None:
        psutil.cpu_percent(interval=None)

    def get_telemetry(self) -> TelemetryState:
        cpu = round(float(psutil.cpu_percent(interval=None)))
        ram = round(float(psutil.virtual_memory().percent))
        return TelemetryState(
            cpu_percent=max(0, min(100, cpu)),
            ram_percent=max(0, min(100, ram)),
        )

    def get_foreground_app(self) -> ForegroundApp:
        return ForegroundApp()
