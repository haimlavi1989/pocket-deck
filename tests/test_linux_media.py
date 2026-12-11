import asyncio
import os
import shutil
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

from pocket_deck.backends.linux.media import MprisMediaBackend, _Player
from pocket_deck.backends.protocols import UnsupportedPlatformError

pytest.importorskip("jeepney")

FAKE_PLAYER = Path(__file__).parent / "helpers" / "fake_mpris_player.py"


def test_player_reads_status_and_title_from_dbus_variants() -> None:
    player = _Player(
        "org.mpris.MediaPlayer2.vlc",
        {
            "PlaybackStatus": ("s", "Paused"),
            "Metadata": ("a{sv}", {"xesam:title": ("s", "  Song A  ")}),
        },
    )
    assert (player.status, player.title) == ("Paused", "Song A")


def test_without_session_bus_state_is_unsupported_and_commands_raise(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("DBUS_SESSION_BUS_ADDRESS", raising=False)
    backend = MprisMediaBackend()

    state = asyncio.run(backend.get_state())
    assert state.supported is False
    assert state.status == "unavailable"
    with pytest.raises(UnsupportedPlatformError, match="D-Bus session bus"):
        asyncio.run(backend.toggle_play_pause())


@pytest.fixture
def session_bus(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    if sys.platform != "linux" or shutil.which("dbus-daemon") is None:
        pytest.skip("Needs dbus-daemon on Linux")
    proc = subprocess.Popen(
        ["dbus-daemon", "--session", "--nofork", "--print-address"],
        stdout=subprocess.PIPE,
        text=True,
    )
    assert proc.stdout is not None
    address = proc.stdout.readline().strip()
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", address)
    try:
        yield address
    finally:
        proc.terminate()
        proc.wait(timeout=5)


def _start_player(name: str, title: str, status: str) -> subprocess.Popen[str]:
    proc = subprocess.Popen(
        [sys.executable, str(FAKE_PLAYER), name, title, status],
        stdout=subprocess.PIPE,
        text=True,
        env=os.environ.copy(),
    )
    assert proc.stdout is not None
    assert proc.stdout.readline().strip() == "READY"
    return proc


def _stop(proc: subprocess.Popen[str]) -> None:
    proc.terminate()
    proc.wait(timeout=5)


def test_no_players_is_supported_idle(session_bus: str) -> None:
    state = asyncio.run(MprisMediaBackend().get_state())
    assert state.supported is True
    assert state.has_session is False
    assert state.status == "idle"


def test_controls_the_playing_player_over_a_paused_one(session_bus: str) -> None:
    paused = _start_player("aaa_paused", "Podcast", "Paused")
    playing = _start_player("zzz_playing", "Song A", "Playing")
    try:
        backend = MprisMediaBackend()

        state = asyncio.run(backend.get_state())
        assert (state.is_playing, state.status, state.title) == (True, "playing", "Song A")
        assert state.has_session is True

        assert asyncio.run(backend.next_track()).title == "Song A (next)"
        assert asyncio.run(backend.prev_track()).title == "Song A"

        # Pausing leaves no player playing, so the state reflects a paused player.
        after_pause = asyncio.run(backend.toggle_play_pause())
        assert after_pause.is_playing is False
        assert after_pause.status == "paused"

        # Nothing plays now; the toggle goes to the first paused player by name.
        resumed = asyncio.run(backend.toggle_play_pause())
        assert (resumed.is_playing, resumed.title) == (True, "Podcast")
    finally:
        _stop(paused)
        _stop(playing)
