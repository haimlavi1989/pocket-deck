import os
import shutil
import subprocess
from collections.abc import Callable
from typing import Any

import pytest

from pocket_deck.backends.linux.audio import PulseAudioBackend, _parse_devices
from pocket_deck.backends.protocols import UnsupportedPlatformError

INFO = """Server String: /run/user/1000/pulse/native
Server Name: PulseAudio (on PipeWire 1.0.5)
Default Sink: alsa_output.usb-headset
Default Source: alsa_input.usb-headset
"""

SINKS = """Sink #47
\tState: RUNNING
\tName: alsa_output.pci-speakers
\tDescription: Built-in Audio Analog Stereo
\tMute: no
\tVolume: front-left: 32768 /  50% / -18.06 dB,   front-right: 32768 /  50% / -18.06 dB
\t        balance 0.00
\tBase Volume: 65536 / 100% / 0.00 dB
\tPorts:
\t\tanalog-output-speaker: Speakers (type: Speaker, priority: 10000, availability unknown)
Sink #52
\tState: IDLE
\tName: alsa_output.usb-headset
\tDescription: USB Headset
\tMute: yes
\tVolume: front-left: 45875 /  70% / -9.29 dB,   front-right: 47185 /  72% / -8.56 dB
\tBase Volume: 65536 / 100% / 0.00 dB
"""

SOURCES = """Source #48
\tName: alsa_output.usb-headset.monitor
\tDescription: Monitor of USB Headset
\tMute: no
\tVolume: mono: 65536 / 100% / 0.00 dB
\tMonitor of Sink: alsa_output.usb-headset
Source #53
\tName: alsa_input.usb-headset
\tDescription: USB Headset Mono
\tMute: yes
\tVolume: mono: 65536 / 100% / 0.00 dB
\tMonitor of Sink: n/a
"""


class FakePactl:
    def __init__(self, outputs: dict[tuple[str, ...], str] | None = None) -> None:
        self.calls: list[tuple[str, ...]] = []
        self.outputs = {
            ("info",): INFO,
            ("list", "sinks"): SINKS,
            ("list", "sources"): SOURCES,
            ("list", "short", "sink-inputs"): "101\t52\t12\tprotocol-native.c\ts16le 2ch 44100Hz\n",
            **(outputs or {}),
        }

    def __call__(self, cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        assert kwargs["env"]["LC_ALL"] == "C"
        args = tuple(cmd[1:])
        self.calls.append(args)
        return subprocess.CompletedProcess(cmd, 0, stdout=self.outputs.get(args, ""), stderr="")


@pytest.fixture
def fake_pactl(monkeypatch: pytest.MonkeyPatch) -> FakePactl:
    fake = FakePactl()
    monkeypatch.setattr(subprocess, "run", fake)
    return fake


def test_parse_devices_reads_names_volume_mute_and_monitors() -> None:
    sinks = _parse_devices(SINKS, "Sink #")
    assert [(s.name, s.description, s.volume, s.muted) for s in sinks] == [
        ("alsa_output.pci-speakers", "Built-in Audio Analog Stereo", 50, False),
        ("alsa_output.usb-headset", "USB Headset", 71, True),
    ]
    sources = _parse_devices(SOURCES, "Source #")
    assert [s.is_monitor for s in sources] == [True, False]


def test_get_state_reports_default_sink_and_mic(fake_pactl: FakePactl) -> None:
    state = PulseAudioBackend().get_state()

    assert state.supported is True
    assert state.volume == 71
    assert state.muted is True
    assert state.mic_muted is True
    assert state.output_device == "USB Headset"
    assert state.output_devices == ["Built-in Audio Analog Stereo", "USB Headset"]


def test_get_state_is_unsupported_when_pactl_cannot_reach_a_server(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def failing(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        raise subprocess.CalledProcessError(1, cmd, stderr="Connection refused")

    monkeypatch.setattr(subprocess, "run", failing)
    backend = PulseAudioBackend()

    assert backend.get_state().supported is False
    with pytest.raises(UnsupportedPlatformError, match="PulseAudio or PipeWire"):
        backend.toggle_mute()


@pytest.mark.parametrize(
    ("action", "expected"),
    [
        (
            lambda b: b.set_volume(140),
            [
                ("set-sink-volume", "@DEFAULT_SINK@", "100%"),
                ("set-sink-mute", "@DEFAULT_SINK@", "0"),
            ],
        ),
        (lambda b: b.set_volume(0), [("set-sink-volume", "@DEFAULT_SINK@", "0%")]),
        (lambda b: b.toggle_mute(), [("set-sink-mute", "@DEFAULT_SINK@", "toggle")]),
        (lambda b: b.toggle_mic_mute(), [("set-source-mute", "@DEFAULT_SOURCE@", "toggle")]),
    ],
)
def test_mutations_issue_pactl_commands(
    fake_pactl: FakePactl,
    action: Callable[[PulseAudioBackend], object],
    expected: list[tuple[str, ...]],
) -> None:
    action(PulseAudioBackend())
    mutations = [c for c in fake_pactl.calls if c[0].startswith("set-")]
    assert mutations == expected


def test_step_volume_is_one_relative_pactl_change(fake_pactl: FakePactl) -> None:
    PulseAudioBackend().step_volume(-5)
    writes = [c for c in fake_pactl.calls if c[0] == "set-sink-volume"]
    assert writes == [("set-sink-volume", "@DEFAULT_SINK@", "-5%")]
    # The default sink in the fixture is muted at 71%, so the step unmutes it.
    assert ("set-sink-mute", "@DEFAULT_SINK@", "0") in fake_pactl.calls


def test_step_volume_caps_a_step_that_ends_above_100(monkeypatch: pytest.MonkeyPatch) -> None:
    loud = SINKS.replace("Mute: yes", "Mute: no").replace("70%", "103%").replace("72%", "103%")
    fake = FakePactl({("list", "sinks"): loud})
    monkeypatch.setattr(subprocess, "run", fake)

    state = PulseAudioBackend().step_volume(5)

    writes = [c for c in fake.calls if c[0] == "set-sink-volume"]
    assert writes == [
        ("set-sink-volume", "@DEFAULT_SINK@", "+5%"),
        ("set-sink-volume", "@DEFAULT_SINK@", "100%"),
    ]
    assert state.volume == 100


def test_step_volume_of_zero_changes_nothing(fake_pactl: FakePactl) -> None:
    PulseAudioBackend().step_volume(0)
    assert not any(c[0].startswith("set-") for c in fake_pactl.calls)


def test_cycle_output_device_wraps_and_moves_running_streams(fake_pactl: FakePactl) -> None:
    PulseAudioBackend().cycle_output_device()

    assert ("set-default-sink", "alsa_output.pci-speakers") in fake_pactl.calls
    assert ("move-sink-input", "101", "alsa_output.pci-speakers") in fake_pactl.calls


def test_cycle_output_device_with_single_sink_changes_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    one_sink = SINKS.split("Sink #52")[0]
    fake = FakePactl({("list", "sinks"): one_sink})
    monkeypatch.setattr(subprocess, "run", fake)

    PulseAudioBackend().cycle_output_device()

    assert not any(c[0] == "set-default-sink" for c in fake.calls)


@pytest.mark.skipif(
    os.environ.get("POCKET_DECK_PULSE_TESTS") != "1",
    reason="Needs a running PulseAudio/PipeWire server (set POCKET_DECK_PULSE_TESTS=1)",
)
def test_against_real_pulseaudio_server() -> None:
    assert shutil.which("pactl") is not None, "pactl is not installed"
    backend = PulseAudioBackend()
    start = backend.get_state()
    assert start.supported is True
    assert len(start.output_devices) >= 2, "integration setup needs two sinks"

    assert backend.set_volume(37).volume == 37
    assert backend.step_volume(5).volume == 42
    assert backend.step_volume(-5).volume == 37
    assert backend.set_volume(98).volume == 98
    assert backend.step_volume(5).volume == 100
    muted = backend.get_state().muted
    assert backend.toggle_mute().muted is (not muted)
    mic = backend.get_state().mic_muted
    assert backend.toggle_mic_mute().mic_muted is (not mic)

    switched = backend.cycle_output_device()
    assert switched.output_device != start.output_device
    assert backend.cycle_output_device().output_device == start.output_device
