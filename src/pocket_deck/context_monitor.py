import ctypes
import logging
import platform
from typing import Any, cast

import psutil

logger = logging.getLogger(__name__)

IS_WINDOWS = platform.system().lower() == "windows"


class SystemContextMonitor:
    """Tracks foreground application context and live CPU/RAM utilization."""

    def __init__(self) -> None:
        psutil.cpu_percent(interval=None)

    def get_telemetry(self) -> dict[str, int]:
        cpu = round(float(psutil.cpu_percent(interval=None)))
        ram = round(float(psutil.virtual_memory().percent))
        return {
            "cpu_percent": max(0, min(100, cpu)),
            "ram_percent": max(0, min(100, ram)),
        }

    def get_foreground_app(self) -> dict[str, str]:
        if not IS_WINDOWS:
            return {"process": "", "title": ""}

        try:
            user32: Any = cast(Any, ctypes).windll.user32
            hwnd: int = int(user32.GetForegroundWindow())
            if not hwnd:
                return {"process": "", "title": ""}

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

            return {"process": proc_name, "title": title}
        except Exception:
            logger.debug("...", exc_info=True)
            return {"process": "", "title": ""}
