"""Linux audio backend driven by ``pactl``.

``pactl`` talks to PulseAudio and to PipeWire through its ``pipewire-pulse`` server, which
covers the default audio stack of current desktop distributions without adding a Python
dependency. Output is parsed with ``LC_ALL=C`` because ``pactl`` localizes its labels.
"""

import logging
import os
import re
import shutil
import subprocess
from dataclasses import dataclass, field

from pocket_deck.backends.protocols import UnsupportedPlatformError
from pocket_deck.state import AudioState

logger = logging.getLogger(__name__)

PACTL_TIMEOUT_S = 2.0
_PERCENT_RE = re.compile(r"(\d+)%")


def pactl_available() -> bool:
    return shutil.which("pactl") is not None


@dataclass
class _Device:
    name: str
    description: str = ""
    muted: bool = False
    volume: int = 0
    is_monitor: bool = False
    extra: dict[str, str] = field(default_factory=dict)


def _parse_devices(output: str, header: str) -> list[_Device]:
    """Parse ``pactl list sinks|sources`` blocks into devices."""
    devices: list[_Device] = []
    current: _Device | None = None
    for raw in output.splitlines():
        line = raw.strip()
        if raw.startswith(header):
            current = _Device(name="")
            devices.append(current)
            continue
        if current is None or ":" not in line:
            continue
        key, _, value = line.partition(":")
        value = value.strip()
        if key == "Name":
            current.name = value
        elif key == "Description":
            current.description = value
        elif key == "Mute":
            current.muted = value.lower() == "yes"
        elif key == "Volume" and not raw.startswith("\t\t"):
            percents = [int(p) for p in _PERCENT_RE.findall(value)]
            if percents:
                # Kept unclamped: pactl allows levels above 100%, and step_volume
                # needs to see them to cap them. get_state clamps for the UI.
                current.volume = max(0, round(sum(percents) / len(percents)))
        elif key == "Monitor of Sink":
            current.is_monitor = value not in {"", "n/a"}
    return [d for d in devices if d.name]


def _parse_info(output: str) -> dict[str, str]:
    info: dict[str, str] = {}
    for line in output.splitlines():
        key, sep, value = line.partition(":")
        if sep:
            info[key.strip()] = value.strip()
    return info


class PulseAudioBackend:
    """Master volume, mute, microphone mute and output switching through ``pactl``."""

    def __init__(self, pactl: str = "pactl") -> None:
        self._pactl = pactl

    def _run(self, *args: str) -> str:
        env = {**os.environ, "LC_ALL": "C"}
        try:
            completed = subprocess.run(
                [self._pactl, *args],
                capture_output=True,
                text=True,
                timeout=PACTL_TIMEOUT_S,
                check=True,
                env=env,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            logger.debug("pactl %s failed", " ".join(args), exc_info=True)
            raise UnsupportedPlatformError(
                "Audio control needs a running PulseAudio or PipeWire server reachable via pactl"
            ) from exc
        return completed.stdout

    def _snapshot(self) -> tuple[dict[str, str], list[_Device], list[_Device]]:
        info = _parse_info(self._run("info"))
        sinks = _parse_devices(self._run("list", "sinks"), "Sink #")
        sources = _parse_devices(self._run("list", "sources"), "Source #")
        return info, sinks, sources

    @staticmethod
    def _default_sink(info: dict[str, str], sinks: list[_Device]) -> _Device | None:
        default_sink = info.get("Default Sink", "")
        return next((s for s in sinks if s.name == default_sink), sinks[0] if sinks else None)

    def get_state(self) -> AudioState:
        try:
            snapshot = self._snapshot()
        except UnsupportedPlatformError:
            return AudioState(supported=False)
        return self._state_from(snapshot)

    def _state_from(
        self, snapshot: tuple[dict[str, str], list[_Device], list[_Device]]
    ) -> AudioState:
        info, sinks, sources = snapshot
        default_source = info.get("Default Source", "")
        sink = self._default_sink(info, sinks)
        source = next((s for s in sources if s.name == default_source), None)

        if sink is None:
            return AudioState(supported=False)

        names = [s.description or s.name for s in sinks]
        active = sink.description or sink.name
        return AudioState(
            supported=True,
            volume=min(100, sink.volume),
            muted=sink.muted,
            mic_muted=source.muted if source is not None and not source.is_monitor else False,
            output_device=active,
            output_devices=names or [active],
        )

    def set_volume(self, level: int) -> AudioState:
        clamped = max(0, min(100, int(level)))
        self._run("set-sink-volume", "@DEFAULT_SINK@", f"{clamped}%")
        if clamped > 0:
            self._run("set-sink-mute", "@DEFAULT_SINK@", "0")
        return self.get_state()

    def step_volume(self, delta: int) -> AudioState:
        step = max(-100, min(100, int(delta)))
        if step == 0:
            return self.get_state()
        # One relative change, applied atomically by the audio server, so two quick
        # taps cannot both read the same starting level. pactl has no way to cap a
        # relative change, so a step that ends above 100% is corrected with a
        # second, absolute call. That only happens near the top of the range.
        self._run("set-sink-volume", "@DEFAULT_SINK@", f"{step:+d}%")
        snapshot = self._snapshot()
        sink = self._default_sink(snapshot[0], snapshot[1])
        if sink is not None and sink.volume > 100:
            return self.set_volume(100)
        if sink is not None and sink.muted and sink.volume > 0:
            # Same as set_volume: changing the level to something audible unmutes.
            self._run("set-sink-mute", "@DEFAULT_SINK@", "0")
            return self.get_state()
        return self._state_from(snapshot)

    def toggle_mute(self) -> AudioState:
        self._run("set-sink-mute", "@DEFAULT_SINK@", "toggle")
        return self.get_state()

    def toggle_mic_mute(self) -> AudioState:
        self._run("set-source-mute", "@DEFAULT_SOURCE@", "toggle")
        return self.get_state()

    def cycle_output_device(self) -> AudioState:
        info, sinks, _ = self._snapshot()
        if len(sinks) > 1:
            default_sink = info.get("Default Sink", "")
            idx = next((i for i, s in enumerate(sinks) if s.name == default_sink), -1)
            target = sinks[(idx + 1) % len(sinks)].name
            self._run("set-default-sink", target)
            # PulseAudio leaves running streams on the old sink; PipeWire already moves them.
            for line in self._run("list", "short", "sink-inputs").splitlines():
                stream_id = line.split("\t", 1)[0].strip()
                if stream_id.isdigit():
                    try:
                        self._run("move-sink-input", stream_id, target)
                    except UnsupportedPlatformError:
                        logger.debug("Could not move stream %s to %s", stream_id, target)
        return self.get_state()
