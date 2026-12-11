import platform
from dataclasses import dataclass

from pocket_deck.backends.linux import X11ContextMonitor, build_linux_monitor
from pocket_deck.backends.null import (
    NullAudioBackend,
    NullContextMonitor,
    NullLanguageBackend,
    NullMediaBackend,
)
from pocket_deck.backends.protocols import (
    AudioBackend,
    ContextMonitorBackend,
    LanguageBackend,
    MediaBackend,
    UnsupportedPlatformError,
)
from pocket_deck.backends.windows import (
    WindowsAudioBackend,
    WindowsContextMonitor,
    WindowsLanguageBackend,
    WindowsMediaBackend,
)


@dataclass
class PlatformBackends:
    audio: AudioBackend
    media: MediaBackend
    language: LanguageBackend
    monitor: ContextMonitorBackend


def build_default_backends(system_name: str | None = None) -> PlatformBackends:
    resolved = (system_name or platform.system()).lower()
    if resolved == "windows":
        return PlatformBackends(
            audio=WindowsAudioBackend(),
            media=WindowsMediaBackend(),
            language=WindowsLanguageBackend(),
            monitor=WindowsContextMonitor(),
        )
    monitor: ContextMonitorBackend = NullContextMonitor()
    if resolved == "linux":
        monitor = build_linux_monitor()
    return PlatformBackends(
        audio=NullAudioBackend(),
        media=NullMediaBackend(),
        language=NullLanguageBackend(),
        monitor=monitor,
    )


__all__ = [
    "AudioBackend",
    "ContextMonitorBackend",
    "LanguageBackend",
    "MediaBackend",
    "NullAudioBackend",
    "NullContextMonitor",
    "NullLanguageBackend",
    "NullMediaBackend",
    "PlatformBackends",
    "UnsupportedPlatformError",
    "WindowsAudioBackend",
    "WindowsContextMonitor",
    "WindowsLanguageBackend",
    "WindowsMediaBackend",
    "X11ContextMonitor",
    "build_default_backends",
]
