import asyncio

import pytest

from pocket_deck.backends import (
    MprisMediaBackend,
    NullAudioBackend,
    NullContextMonitor,
    NullLanguageBackend,
    NullMediaBackend,
    PulseAudioBackend,
    UnsupportedPlatformError,
    WindowsAudioBackend,
    WindowsContextMonitor,
    WindowsLanguageBackend,
    WindowsMediaBackend,
    build_default_backends,
)
from pocket_deck.state import (
    AudioState,
    ForegroundApp,
    LanguageState,
    MediaState,
    TelemetryState,
)


def test_build_default_backends_selects_by_platform(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.setattr("pocket_deck.backends.pactl_available", lambda: False)
    monkeypatch.setattr("pocket_deck.backends.jeepney_available", lambda: False)
    win = build_default_backends("Windows")
    assert isinstance(win.audio, WindowsAudioBackend)
    assert isinstance(win.media, WindowsMediaBackend)
    assert isinstance(win.language, WindowsLanguageBackend)
    assert isinstance(win.monitor, WindowsContextMonitor)
    assert win.monitor.supports_foreground is True

    for os_name in ("Linux", "Darwin"):
        non_win = build_default_backends(os_name)
        assert isinstance(non_win.audio, NullAudioBackend)
        assert isinstance(non_win.media, NullMediaBackend)
        assert isinstance(non_win.language, NullLanguageBackend)
        assert isinstance(non_win.monitor, NullContextMonitor)
        assert non_win.monitor.supports_foreground is False


def test_null_backends_report_unsupported_and_raise_on_mutations() -> None:
    audio = NullAudioBackend()
    assert audio.get_state() == AudioState(
        supported=False,
        volume=0,
        muted=False,
        mic_muted=False,
        output_device="",
        output_devices=[],
    )
    with pytest.raises(UnsupportedPlatformError):
        audio.set_volume(80)
    with pytest.raises(UnsupportedPlatformError):
        audio.step_volume(5)
    with pytest.raises(UnsupportedPlatformError):
        audio.toggle_mute()
    with pytest.raises(UnsupportedPlatformError):
        audio.toggle_mic_mute()
    with pytest.raises(UnsupportedPlatformError):
        audio.cycle_output_device()

    media = NullMediaBackend()
    assert asyncio.run(media.get_state()) == MediaState(
        supported=False,
        is_playing=False,
        status="unavailable",
        title="",
        has_session=False,
    )
    with pytest.raises(UnsupportedPlatformError):
        asyncio.run(media.toggle_play_pause())
    with pytest.raises(UnsupportedPlatformError):
        asyncio.run(media.next_track())
    with pytest.raises(UnsupportedPlatformError):
        asyncio.run(media.prev_track())

    lang = NullLanguageBackend()
    assert lang.get_state() == LanguageState(supported=False, current="", layouts=[])
    with pytest.raises(UnsupportedPlatformError):
        lang.cycle_language()
    with pytest.raises(UnsupportedPlatformError):
        lang.set_language("he")

    monitor = NullContextMonitor()
    assert monitor.supports_foreground is False
    assert monitor.get_foreground_app() == ForegroundApp(process="", title="")
    telemetry = monitor.get_telemetry()
    assert isinstance(telemetry, TelemetryState)
    assert 0 <= telemetry.cpu_percent <= 100
    assert 0 <= telemetry.ram_percent <= 100


def test_build_default_backends_uses_pactl_on_linux_only(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("pocket_deck.backends.pactl_available", lambda: True)

    assert isinstance(build_default_backends("Linux").audio, PulseAudioBackend)
    assert isinstance(build_default_backends("Darwin").audio, NullAudioBackend)
    assert isinstance(build_default_backends("Windows").audio, WindowsAudioBackend)


def test_build_default_backends_uses_mpris_on_linux_only(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("pocket_deck.backends.jeepney_available", lambda: True)

    assert isinstance(build_default_backends("Linux").media, MprisMediaBackend)
    assert isinstance(build_default_backends("Darwin").media, NullMediaBackend)
    assert isinstance(build_default_backends("Windows").media, WindowsMediaBackend)
