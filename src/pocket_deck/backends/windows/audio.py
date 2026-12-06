import logging
import warnings
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from pocket_deck.state import AudioState

logger = logging.getLogger(__name__)


@contextmanager
def _com_scope() -> Iterator[None]:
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


class WindowsAudioBackend:
    """Windows Core Audio backend backed by pycaw."""

    def get_state(self) -> AudioState:
        with _com_scope():
            from pycaw.constants import DEVICE_STATE, EDataFlow
            from pycaw.pycaw import AudioUtilities

            vol_pct = 0
            muted = False
            active_name = "Default Output"
            device_names: list[str] = []

            try:
                speakers = AudioUtilities.GetSpeakers()
                if speakers:
                    active_name = getattr(speakers, "FriendlyName", None) or "Speakers"
                    endpoint = _get_endpoint(speakers)
                    raw_pct = round(float(endpoint.GetMasterVolumeLevelScalar()) * 100)
                    vol_pct = max(0, min(100, raw_pct))
                    muted = bool(endpoint.GetMute())
            except Exception:
                logger.debug("Failed reading Windows speaker volume state", exc_info=True)

            mic_muted = False
            try:
                mic = AudioUtilities.GetMicrophone()
                if mic:
                    mic_muted = bool(_get_endpoint(mic).GetMute())
            except Exception:
                logger.debug("Failed reading Windows microphone mute state", exc_info=True)

            try:
                devices = AudioUtilities.GetAllDevices(
                    data_flow=EDataFlow.eRender.value,
                    device_state=DEVICE_STATE.ACTIVE.value,
                )
                device_names = [d.FriendlyName for d in devices if getattr(d, "FriendlyName", None)]
            except Exception:
                logger.debug("Failed enumerating Windows audio render devices", exc_info=True)
                device_names = [active_name]

            return AudioState(
                supported=True,
                volume=vol_pct,
                muted=muted,
                mic_muted=mic_muted,
                output_device=active_name,
                output_devices=device_names or [active_name],
            )

    def set_volume(self, level: int) -> AudioState:
        clamped = max(0, min(100, int(level)))
        with _com_scope():
            from pycaw.pycaw import AudioUtilities

            speakers = AudioUtilities.GetSpeakers()
            if speakers:
                endpoint = _get_endpoint(speakers)
                endpoint.SetMasterVolumeLevelScalar(clamped / 100.0, None)
                if clamped > 0 and bool(endpoint.GetMute()):
                    endpoint.SetMute(0, None)
        return self.get_state()

    def step_volume(self, delta: int) -> AudioState:
        current = self.get_state().volume
        return self.set_volume(current + delta)

    def toggle_mute(self) -> AudioState:
        with _com_scope():
            from pycaw.pycaw import AudioUtilities

            speakers = AudioUtilities.GetSpeakers()
            if speakers:
                endpoint = _get_endpoint(speakers)
                endpoint.SetMute(0 if bool(endpoint.GetMute()) else 1, None)
        return self.get_state()

    def toggle_mic_mute(self) -> AudioState:
        with _com_scope():
            from pycaw.pycaw import AudioUtilities

            mic = AudioUtilities.GetMicrophone()
            if mic:
                endpoint = _get_endpoint(mic)
                endpoint.SetMute(0 if bool(endpoint.GetMute()) else 1, None)
        return self.get_state()

    def cycle_output_device(self) -> AudioState:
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
