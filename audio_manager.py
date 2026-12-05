import logging
import platform
import warnings
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

logger = logging.getLogger(__name__)
IS_WINDOWS = platform.system().lower() == "windows"


@contextmanager
def _com_scope() -> Iterator[None]:
    if not IS_WINDOWS:
        yield
        return
    import comtypes as _comtypes

    comtypes: Any = _comtypes
    initialized = False
    try:
        comtypes.CoInitialize()
        initialized = True
    except OSError:
        initialized = False
    try:
        with warnings.catch_warnings():
            warnings.filterwarnings("ignore", category=UserWarning, module="pycaw")
            yield
    finally:
        if initialized:
            comtypes.CoUninitialize()


def _get_endpoint(device: Any) -> Any:
    if hasattr(device, "EndpointVolume"):
        return device.EndpointVolume
    from comtypes import CLSCTX_ALL
    from pycaw.pycaw import IAudioEndpointVolume

    interface = device.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
    return interface.QueryInterface(IAudioEndpointVolume)


class AudioController:
    """Windows Core Audio controller backed by pycaw with cross-platform fallback."""

    def __init__(self) -> None:
        self._fallback_volume = 65
        self._fallback_muted = False
        self._fallback_mic_muted = False
        self._fallback_devices = ["Speakers", "Headphones"]
        self._fallback_idx = 0

    def get_state(self) -> dict[str, Any]:
        if not IS_WINDOWS:
            return {
                "volume": self._fallback_volume,
                "muted": self._fallback_muted,
                "mic_muted": self._fallback_mic_muted,
                "output_device": self._fallback_devices[self._fallback_idx],
                "output_devices": self._fallback_devices,
            }

        with _com_scope():
            from pycaw.constants import DEVICE_STATE, EDataFlow
            from pycaw.pycaw import AudioUtilities

            vol_pct = 50
            muted = False
            active_name = "Default Output"
            device_names: list[str] = []

            try:
                speakers = AudioUtilities.GetSpeakers()
                if speakers:
                    active_name = getattr(speakers, "FriendlyName", None) or "Speakers"
                    endpoint = _get_endpoint(speakers)
                    vol_pct = round(float(endpoint.GetMasterVolumeLevelScalar()) * 100)
                    muted = bool(endpoint.GetMute())
            except Exception:
                logger.debug("...", exc_info=True)
                pass

            mic_muted = False
            try:
                mic = AudioUtilities.GetMicrophone()
                if mic:
                    mic_muted = bool(_get_endpoint(mic).GetMute())
            except Exception:
                logger.debug("...", exc_info=True)
                pass

            try:
                devices = AudioUtilities.GetAllDevices(
                    data_flow=EDataFlow.eRender.value,
                    device_state=DEVICE_STATE.ACTIVE.value,
                )
                device_names = [d.FriendlyName for d in devices if getattr(d, "FriendlyName", None)]
            except Exception:
                logger.debug("...", exc_info=True)
                device_names = [active_name]

            return {
                "volume": vol_pct,
                "muted": muted,
                "mic_muted": mic_muted,
                "output_device": active_name,
                "output_devices": device_names or [active_name],
            }

    def set_volume(self, level: int) -> dict[str, Any]:
        clamped = max(0, min(100, int(level)))
        if not IS_WINDOWS:
            self._fallback_volume = clamped
            return self.get_state()

        with _com_scope():
            from pycaw.pycaw import AudioUtilities

            speakers = AudioUtilities.GetSpeakers()
            if speakers:
                endpoint = _get_endpoint(speakers)
                endpoint.SetMasterVolumeLevelScalar(clamped / 100.0, None)
                if clamped > 0 and bool(endpoint.GetMute()):
                    endpoint.SetMute(0, None)
        return self.get_state()

    def step_volume(self, delta: int) -> dict[str, Any]:
        current = self.get_state()["volume"]
        return self.set_volume(current + delta)

    def toggle_mute(self) -> dict[str, Any]:
        if not IS_WINDOWS:
            self._fallback_muted = not self._fallback_muted
            return self.get_state()

        with _com_scope():
            from pycaw.pycaw import AudioUtilities

            speakers = AudioUtilities.GetSpeakers()
            if speakers:
                endpoint = _get_endpoint(speakers)
                endpoint.SetMute(0 if bool(endpoint.GetMute()) else 1, None)
        return self.get_state()

    def toggle_mic_mute(self) -> dict[str, Any]:
        if not IS_WINDOWS:
            self._fallback_mic_muted = not self._fallback_mic_muted
            return self.get_state()

        with _com_scope():
            from pycaw.pycaw import AudioUtilities

            mic = AudioUtilities.GetMicrophone()
            if mic:
                endpoint = _get_endpoint(mic)
                endpoint.SetMute(0 if bool(endpoint.GetMute()) else 1, None)
        return self.get_state()

    def cycle_output_device(self) -> dict[str, Any]:
        if not IS_WINDOWS:
            self._fallback_idx = (self._fallback_idx + 1) % len(self._fallback_devices)
            return self.get_state()

        with _com_scope():
            from pycaw.constants import DEVICE_STATE, EDataFlow, ERole
            from pycaw.pycaw import AudioUtilities

            devices = [
                d
                for d in AudioUtilities.GetAllDevices(
                    data_flow=EDataFlow.eRender.value,
                    device_state=DEVICE_STATE.ACTIVE.value,
                )
                if getattr(d, "FriendlyName", None) and getattr(d, "id", None)
            ]
            if len(devices) > 1:
                current = AudioUtilities.GetSpeakers()
                current_id = getattr(current, "id", None)
                idx = next((i for i, d in enumerate(devices) if d.id == current_id), -1)
                next_dev = devices[(idx + 1) % len(devices)]
                AudioUtilities.SetDefaultDevice(
                    next_dev.id,
                    roles=[ERole.eConsole, ERole.eMultimedia, ERole.eCommunications],
                )
        return self.get_state()
