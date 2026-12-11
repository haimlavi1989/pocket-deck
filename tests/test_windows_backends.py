import asyncio
import ctypes
import sys
import time
from types import ModuleType, SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock

import psutil
import pytest

from pocket_deck.backends.windows import (
    WindowsAudioBackend,
    WindowsContextMonitor,
    WindowsLanguageBackend,
    WindowsMediaBackend,
)
from pocket_deck.state import AudioState


def _install_fake_pycaw(monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    speaker_vol: dict[str, float | int] = {"scalar": 0.5, "muted": 0}
    mic_muted: dict[str, float | int] = {"muted": 0}
    default_dev = {"id": "dev-1"}

    class FakeEndpoint:
        def __init__(self, store: dict[str, float | int]) -> None:
            self._store = store

        def GetMasterVolumeLevelScalar(self) -> float:
            return float(self._store["scalar"])

        def SetMasterVolumeLevelScalar(self, val: float, _: object) -> None:
            self._store["scalar"] = val

        def GetMute(self) -> int:
            return int(self._store["muted"])

        def SetMute(self, val: int, _: object) -> None:
            self._store["muted"] = val

    devices = [
        SimpleNamespace(
            id="dev-1",
            FriendlyName="Speakers",
            EndpointVolume=FakeEndpoint(speaker_vol),
        ),
        SimpleNamespace(
            id="dev-2",
            FriendlyName="Headphones",
            EndpointVolume=FakeEndpoint(speaker_vol),
        ),
    ]
    mic_dev = SimpleNamespace(EndpointVolume=FakeEndpoint(mic_muted))

    class FakeAudioUtilities:
        @staticmethod
        def GetSpeakers() -> SimpleNamespace:
            return next(d for d in devices if d.id == default_dev["id"])

        @staticmethod
        def GetMicrophone() -> SimpleNamespace:
            return mic_dev

        @staticmethod
        def GetAllDevices(**_: object) -> list[SimpleNamespace]:
            return devices

        @staticmethod
        def SetDefaultDevice(dev_id: str, **_: object) -> None:
            default_dev["id"] = dev_id

    fake_comtypes = cast(Any, ModuleType("comtypes"))
    fake_comtypes.CoInitialize = MagicMock()
    fake_comtypes.CoUninitialize = MagicMock()

    fake_pycaw_mod = cast(Any, ModuleType("pycaw.pycaw"))
    fake_pycaw_mod.AudioUtilities = FakeAudioUtilities

    fake_constants = cast(Any, ModuleType("pycaw.constants"))
    fake_constants.DEVICE_STATE = SimpleNamespace(ACTIVE=SimpleNamespace(value=1))
    fake_constants.EDataFlow = SimpleNamespace(eRender=SimpleNamespace(value=0))
    fake_constants.ERole = SimpleNamespace(eConsole=0, eMultimedia=1, eCommunications=2)

    monkeypatch.setitem(sys.modules, "comtypes", fake_comtypes)
    monkeypatch.setitem(sys.modules, "pycaw", ModuleType("pycaw"))
    monkeypatch.setitem(sys.modules, "pycaw.pycaw", fake_pycaw_mod)
    monkeypatch.setitem(sys.modules, "pycaw.constants", fake_constants)
    return default_dev


def test_windows_audio_get_state_and_volume(monkeypatch: pytest.MonkeyPatch) -> None:
    _install_fake_pycaw(monkeypatch)
    backend = WindowsAudioBackend()

    initial = backend.get_state()
    assert initial.supported is True
    assert initial.volume == 50
    assert initial.output_device == "Speakers"
    assert initial.output_devices == ["Speakers", "Headphones"]

    assert backend.set_volume(75).volume == 75
    assert backend.step_volume(-10).volume == 65


def test_windows_audio_mute_and_device_cycle(monkeypatch: pytest.MonkeyPatch) -> None:
    _install_fake_pycaw(monkeypatch)
    backend = WindowsAudioBackend()

    assert backend.toggle_mute().muted is True
    assert backend.toggle_mic_mute().mic_muted is True
    assert backend.cycle_output_device().output_device == "Headphones"


@pytest.mark.skipif(sys.platform != "win32", reason="Requires real Windows audio stack")
def test_windows_audio_get_state_live_without_fakes() -> None:
    state = WindowsAudioBackend().get_state()
    assert isinstance(state, AudioState)
    assert state.supported is True
    assert 0 <= state.volume <= 100
    assert isinstance(state.output_devices, list)


def _install_fake_smtc(monkeypatch: pytest.MonkeyPatch) -> tuple[MagicMock, MagicMock]:
    session = MagicMock()
    session.get_playback_info.return_value = SimpleNamespace(playback_status=4)
    session.try_get_media_properties_async = AsyncMock(
        return_value=SimpleNamespace(title="  Focus Track  ")
    )
    session.try_toggle_play_pause_async = AsyncMock(return_value=True)
    session.try_skip_next_async = AsyncMock(return_value=False)
    session.try_skip_previous_async = AsyncMock(return_value=True)

    manager = MagicMock()
    manager.get_current_session.return_value = session
    manager.get_sessions.return_value = [session]

    smtc_cls = SimpleNamespace(request_async=AsyncMock(return_value=manager))
    fake_control = cast(Any, ModuleType("winrt.windows.media.control"))
    fake_control.GlobalSystemMediaTransportControlsSessionManager = smtc_cls

    for name in ("winrt", "winrt.windows", "winrt.windows.media"):
        monkeypatch.setitem(sys.modules, name, ModuleType(name))
    monkeypatch.setitem(sys.modules, "winrt.windows.media.control", fake_control)
    return session, manager


def test_windows_media_smtc_playback_and_idle(monkeypatch: pytest.MonkeyPatch) -> None:
    _, manager = _install_fake_smtc(monkeypatch)
    backend = WindowsMediaBackend()

    playing = asyncio.run(backend.get_state())
    assert playing.supported is True
    assert playing.is_playing is True
    assert playing.status == "playing"
    assert playing.title == "Focus Track"
    assert playing.has_session is True

    manager.get_current_session.return_value = None
    manager.get_sessions.return_value = []
    monkeypatch.setattr(
        "pocket_deck.backends.windows.media._is_audio_playing_fallback",
        lambda: False,
    )
    idle = asyncio.run(backend.get_state())
    assert idle.status == "idle"

    monkeypatch.setattr(
        "pocket_deck.backends.windows.media._is_audio_playing_fallback",
        lambda: True,
    )
    fallback_playing = asyncio.run(backend.get_state())
    assert fallback_playing.is_playing is True
    assert fallback_playing.status == "playing"
    assert fallback_playing.has_session is False
    assert idle.has_session is False


def test_windows_media_controls_and_sendinput_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(time, "sleep", lambda _: None)
    fake_user32 = MagicMock()
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(user32=fake_user32), raising=False)
    session, _ = _install_fake_smtc(monkeypatch)
    backend = WindowsMediaBackend()

    asyncio.run(backend.toggle_play_pause())
    session.try_toggle_play_pause_async.assert_awaited_once()

    asyncio.run(backend.next_track())
    assert fake_user32.SendInput.call_count == 2

    asyncio.run(backend.prev_track())
    session.try_skip_previous_async.assert_awaited_once()


def _install_fake_lang_win32(monkeypatch: pytest.MonkeyPatch) -> list[tuple[int, int, int, int]]:
    monkeypatch.setattr(time, "sleep", lambda _: None)
    active = {"hkl": 0x04090409}
    posted: list[tuple[int, int, int, int]] = []

    class FakeUser32:
        def __init__(self) -> None:
            self.GetForegroundWindow = MagicMock(return_value=100)
            self.GetWindowThreadProcessId = MagicMock(return_value=200)
            self.GetKeyboardLayout = MagicMock(side_effect=lambda _: active["hkl"])
            self.GetKeyboardLayoutList = MagicMock(side_effect=self._layout_list)
            self.GetGUIThreadInfo = MagicMock(return_value=0)
            self.PostMessageW = MagicMock(side_effect=self._post)

        def _layout_list(self, count: int, buf: object) -> int:
            hkls = [0x04090409, 0x040D040D]
            if count == 0:
                return len(hkls)
            for idx, val in enumerate(hkls):
                buf[idx] = val  # type: ignore[index]
            return len(hkls)

        def _post(self, hwnd: int, msg: int, wparam: int, lparam: int) -> int:
            posted.append((hwnd, msg, wparam, lparam))
            active["hkl"] = lparam
            return 1

    class FakeKernel32:
        def __init__(self) -> None:
            self.GetLocaleInfoW = MagicMock(side_effect=self._locale_info)

        def _locale_info(
            self,
            lang_id: int,
            _: int,
            buf: ctypes.Array[ctypes.c_wchar],
            __: int,
        ) -> int:
            code = {0x0409: "en", 0x040D: "he"}.get(lang_id, "")
            buf.value = code
            return len(code)

    monkeypatch.setitem(sys.modules, "win32", ModuleType("win32"))
    monkeypatch.setattr(
        ctypes,
        "windll",
        SimpleNamespace(user32=FakeUser32(), kernel32=FakeKernel32()),
        raising=False,
    )
    return posted


def test_windows_language_inspect_and_cycle(monkeypatch: pytest.MonkeyPatch) -> None:
    posted = _install_fake_lang_win32(monkeypatch)
    backend = WindowsLanguageBackend()

    st = backend.get_state()
    assert st.supported is True
    assert st.current == "EN"
    assert st.layouts == ["EN", "HE"]

    cycled = backend.cycle_language()
    assert cycled.current == "HE"
    assert len(posted) == 1


def test_windows_language_set_language_idempotent_and_switch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    posted = _install_fake_lang_win32(monkeypatch)
    backend = WindowsLanguageBackend()

    assert backend.set_language("en").current == "EN"
    assert len(posted) == 0

    assert backend.set_language("he").current == "HE"
    assert len(posted) == 1


def test_windows_context_monitor_telemetry_and_foreground(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FakeUser32:
        def GetForegroundWindow(self) -> int:
            return 555

        def GetWindowTextLengthW(self, _: int) -> int:
            return 11

        def GetWindowTextW(self, _: int, buf: ctypes.Array[ctypes.c_wchar], __: int) -> int:
            buf.value = "Pocket Deck"
            return 11

        def GetWindowThreadProcessId(self, _: int, pid_ptr: object) -> int:
            if hasattr(pid_ptr, "_obj"):
                pid_ptr._obj.value = 4321
            return 1

    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(user32=FakeUser32()), raising=False)
    monkeypatch.setattr(
        psutil,
        "Process",
        lambda pid: SimpleNamespace(name=lambda: f"Cursor_{pid}.exe"),
    )

    monitor = WindowsContextMonitor()
    tel = monitor.get_telemetry()
    assert 0 <= tel.cpu_percent <= 100
    assert 0 <= tel.ram_percent <= 100

    fg = monitor.get_foreground_app()
    assert fg.process == "cursor_4321.exe"
    assert fg.title == "Pocket Deck"


def test_windows_media_input_struct_size_on_x64() -> None:
    import ctypes
    import sys

    from pocket_deck.backends.windows.media import _INPUT

    if sys.platform != "win32" or ctypes.sizeof(ctypes.c_void_p) != 8:
        pytest.skip("x64 Windows INPUT struct size check")
    assert ctypes.sizeof(_INPUT) == 40


def test_windows_media_pycaw_fallback_paths(monkeypatch: pytest.MonkeyPatch) -> None:
    import sys
    from collections.abc import Iterator
    from contextlib import contextmanager
    from types import ModuleType, SimpleNamespace

    from pocket_deck.backends.windows.media import _is_audio_playing_fallback

    @contextmanager
    def _noop_com_scope() -> Iterator[None]:
        yield

    class _FakeMeter:
        def __init__(self, peak: float) -> None:
            self._peak = peak

        def GetPeakValue(self) -> float:
            return self._peak

    class _FakeInterface:
        def __init__(self, peak: float) -> None:
            self._peak = peak

        def QueryInterface(self, _iid: object) -> _FakeMeter:
            return _FakeMeter(self._peak)

    class _FakeRawDevice:
        def __init__(self, peak: float) -> None:
            self._peak = peak

        def Activate(self, _iid: object, _clsctx: object, _params: object) -> _FakeInterface:
            return _FakeInterface(self._peak)

    peak_holder = {"value": 0.25}
    fake_pycaw_mod = ModuleType("pycaw.pycaw")
    fake_pycaw_mod.IAudioMeterInformation = SimpleNamespace(_iid_="fake-iid")  # type: ignore[attr-defined]
    fake_pycaw_mod.AudioUtilities = SimpleNamespace(  # type: ignore[attr-defined]
        GetSpeakers=lambda: SimpleNamespace(_dev=_FakeRawDevice(peak_holder["value"]))
    )
    fake_pycaw_pkg = ModuleType("pycaw")
    fake_comtypes = ModuleType("comtypes")
    fake_comtypes.CLSCTX_ALL = 1  # type: ignore[attr-defined]

    monkeypatch.setitem(sys.modules, "comtypes", fake_comtypes)
    monkeypatch.setitem(sys.modules, "pycaw", fake_pycaw_pkg)
    monkeypatch.setitem(sys.modules, "pycaw.pycaw", fake_pycaw_mod)
    monkeypatch.setattr("pocket_deck.backends.windows.audio._com_scope", _noop_com_scope)

    assert _is_audio_playing_fallback() is True

    peak_holder["value"] = 0.0
    assert _is_audio_playing_fallback() is False

    fake_pycaw_mod.AudioUtilities = SimpleNamespace(GetSpeakers=lambda: None)  # type: ignore[attr-defined]
    assert _is_audio_playing_fallback() is False
