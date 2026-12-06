import ctypes
import logging
from typing import Any, cast

import psutil

from pocket_deck.state import ForegroundApp, TelemetryState

logger = logging.getLogger(__name__)


class WindowsContextMonitor:
    """Tracks foreground Windows application context and live CPU/RAM utilization."""

    supports_foreground: bool = True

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
        try:
            user32: Any = cast(Any, ctypes).windll.user32
            hwnd: int = int(user32.GetForegroundWindow())
            if not hwnd:
                return ForegroundApp()

            length: int = int(user32.GetWindowTextLengthW(hwnd))
            title = ""
            if length > 0:
                buf = ctypes.create_unicode_buffer(length + 1)
                user32.GetWindowTextW(hwnd, buf, length + 1)
                title = str(buf.value).strip()

            pid = ctypes.c_ulong(0)
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            proc_name = ""
            if pid.value:
                proc_name = psutil.Process(int(pid.value)).name().lower()

            return ForegroundApp(process=proc_name, title=title)
        except Exception:
            logger.debug("Failed reading Windows foreground window", exc_info=True)
            return ForegroundApp()
