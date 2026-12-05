import asyncio

from pocket_deck.backends import (
    NullAudioBackend,
    NullContextMonitor,
    NullLanguageBackend,
    NullMediaBackend,
    WindowsAudioBackend,
    WindowsContextMonitor,
    WindowsLanguageBackend,
    WindowsMediaBackend,
    build_default_backends,
)


def test_build_default_backends_selects_by_platform() -> None:
    win = build_default_backends("Windows")
    assert isinstance(win.audio, WindowsAudioBackend)
    assert isinstance(win.media, WindowsMediaBackend)
    assert isinstance(win.language, WindowsLanguageBackend)
    assert isinstance(win.monitor, WindowsContextMonitor)

    for os_name in ("Linux", "Darwin"):
        non_win = build_default_backends(os_name)
        assert isinstance(non_win.audio, NullAudioBackend)
        assert isinstance(non_win.media, NullMediaBackend)
        assert isinstance(non_win.language, NullLanguageBackend)
        assert isinstance(non_win.monitor, NullContextMonitor)


def test_null_backends_return_honest_empty_state_without_fake_data() -> None:
    audio = NullAudioBackend()
    expected_audio = {
        "volume": 0,
        "muted": False,
        "mic_muted": False,
        "output_device": "",
        "output_devices": [],
    }
    assert audio.get_state() == expected_audio
    assert audio.set_volume(80) == expected_audio
    assert audio.step_volume(10) == expected_audio
    assert audio.toggle_mute() == expected_audio
    assert audio.toggle_mic_mute() == expected_audio
    assert audio.cycle_output_device() == expected_audio

    media = NullMediaBackend()
    expected_media = {
        "is_playing": False,
        "status": "unavailable",
        "title": "",
        "has_session": False,
    }
    assert asyncio.run(media.get_state()) == expected_media
    assert asyncio.run(media.toggle_play_pause()) == expected_media
    assert asyncio.run(media.next_track()) == expected_media
    assert asyncio.run(media.prev_track()) == expected_media

    lang = NullLanguageBackend()
    expected_lang = {"current": "", "layouts": []}
    assert lang.get_state() == expected_lang
    assert lang.cycle_language() == expected_lang
    assert lang.set_language("he") == expected_lang

    monitor = NullContextMonitor()
    assert monitor.get_foreground_app() == {"process": "", "title": ""}
    telemetry = monitor.get_telemetry()
    assert 0 <= telemetry["cpu_percent"] <= 100
    assert 0 <= telemetry["ram_percent"] <= 100
