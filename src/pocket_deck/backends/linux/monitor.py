"""Foreground window detection for Linux desktops running X11 (or apps under XWayland)."""

import logging
import os
import threading
from typing import Any

import psutil

from pocket_deck.backends.null import NullContextMonitor
from pocket_deck.state import ForegroundApp

logger = logging.getLogger(__name__)


def _decode(value: Any) -> str:
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    if isinstance(value, str):
        return value
    return ""


class X11ContextMonitor(NullContextMonitor):
    """Reads the active window from the EWMH ``_NET_ACTIVE_WINDOW`` root property.

    The process name comes from ``_NET_WM_PID`` through psutil. When the pid is
    missing or belongs to another pid namespace (Flatpak, Snap), the window's
    ``WM_CLASS`` instance name is used instead.

    Uses ``Xlib``, which pyautogui already installs on Linux, so this adds no
    dependency. Construction raises ``OSError`` when no X display is reachable.
    """

    supports_foreground: bool = True

    def __init__(self, display_name: str | None = None) -> None:
        super().__init__()
        try:
            from Xlib import X, display
        except Exception as exc:  # pragma: no cover - Xlib ships with pyautogui on Linux
            raise OSError("python Xlib is not installed") from exc
        try:
            self._display: Any = display.Display(display_name)
        except Exception as exc:
            raise OSError(
                f"Cannot open X display {display_name or os.environ.get('DISPLAY')!r}"
            ) from exc
        self._any_type: int = int(X.AnyPropertyType)
        self._lock = threading.Lock()
        self._root: Any = self._display.screen().root
        atom = self._display.intern_atom
        self._net_active_window = int(atom("_NET_ACTIVE_WINDOW"))
        self._net_wm_name = int(atom("_NET_WM_NAME"))
        self._net_wm_pid = int(atom("_NET_WM_PID"))
        self._utf8_string = int(atom("UTF8_STRING"))
        self._wm_name = int(atom("WM_NAME"))
        self._wm_class = int(atom("WM_CLASS"))

    def _property(self, window: Any, prop: int, prop_type: int | None = None) -> Any:
        reply = window.get_full_property(prop, self._any_type if prop_type is None else prop_type)
        return None if reply is None else reply.value

    def _active_window(self) -> Any:
        value = self._property(self._root, self._net_active_window)
        if not value:
            return None
        window_id = int(value[0])
        if window_id == 0:
            return None
        return self._display.create_resource_object("window", window_id)

    def _title(self, window: Any) -> str:
        title = _decode(self._property(window, self._net_wm_name, self._utf8_string))
        if not title:
            title = _decode(self._property(window, self._wm_name))
        return title.strip()

    def _process_name(self, window: Any) -> str:
        pid_value = self._property(window, self._net_wm_pid)
        if pid_value:
            try:
                return str(psutil.Process(int(pid_value[0])).name()).lower()
            except (psutil.Error, ValueError):
                logger.debug("Active window pid is not visible to psutil", exc_info=True)
        wm_class = _decode(self._property(window, self._wm_class))
        instance = wm_class.split("\0", 1)[0]
        return instance.strip().lower()

    def get_foreground_app(self) -> ForegroundApp:
        with self._lock:
            try:
                window = self._active_window()
                if window is None:
                    return ForegroundApp()
                return ForegroundApp(process=self._process_name(window), title=self._title(window))
            except Exception:
                logger.debug("Failed reading the X11 active window", exc_info=True)
                return ForegroundApp()


def x11_display_configured() -> bool:
    return bool(os.environ.get("DISPLAY"))


def build_linux_monitor() -> NullContextMonitor:
    """Return an X11 monitor when a display is reachable, otherwise telemetry only."""
    if x11_display_configured():
        try:
            return X11ContextMonitor()
        except OSError as exc:
            logger.info(
                "No reachable X display, so foreground window detection is off: %s",
                exc.__cause__ or exc,
            )
    return NullContextMonitor()
