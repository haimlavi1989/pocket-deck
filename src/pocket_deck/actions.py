import ctypes
import logging
import os
import platform
import shutil
import subprocess
import time
import webbrowser
from pathlib import Path
from typing import Any, cast
from urllib.parse import urlparse

from pocket_deck.backends.protocols import UnsupportedPlatformError
from pocket_deck.models import ALLOWED_URL_SCHEMES, ActionType, ButtonConfig

logger = logging.getLogger(__name__)

OS_NAME = platform.system().lower()

VK_MAP: dict[str, int] = {
    **{chr(c): c - 32 for c in range(ord("a"), ord("z") + 1)},
    **{str(d): 0x30 + d for d in range(10)},
    **{f"f{n}": 0x6F + n for n in range(1, 13)},
    "win": 0x5B,
    "winleft": 0x5B,
    "ctrl": 0x11,
    "shift": 0x10,
    "alt": 0x12,
    "tab": 0x09,
    "enter": 0x0D,
    "esc": 0x1B,
    "space": 0x20,
    "backspace": 0x08,
    "delete": 0x2E,
    "left": 0x25,
    "up": 0x26,
    "right": 0x27,
    "down": 0x28,
    "=": 0xBB,
    ",": 0xBC,
    "-": 0xBD,
    ".": 0xBE,
    "oem_period": 0xBE,
    "/": 0xBF,
    "`": 0xC0,
    "[": 0xDB,
    "\\": 0xDC,
    "]": 0xDD,
    "nexttrack": 0xB0,
    "prevtrack": 0xB1,
    "mediastop": 0xB2,
    "playpause": 0xB3,
}

MEDIA_VKS = {0xB0, 0xB1, 0xB2, 0xB3}
EXTENDED_VKS = {0x5B, 0x25, 0x26, 0x27, 0x28, 0x2E} | MEDIA_VKS


def _get_pyautogui() -> Any:
    # pyautogui needs an X11 display on Linux and exits the interpreter (SystemExit) when
    # its tkinter-based helpers are missing, so turn every load failure into a clear,
    # catchable "unsupported" error instead of letting it escape the request handler.
    try:
        import pyautogui
    except (Exception, SystemExit) as exc:
        logger.debug("pyautogui failed to load", exc_info=True)
        hint = ""
        if OS_NAME == "linux":
            hint = (
                " On Linux it needs an X11 session (DISPLAY set, not Wayland-only)"
                " and the python3-tk package."
            )
        raise UnsupportedPlatformError(
            f"Keyboard simulation is not available on this host.{hint}"
        ) from exc

    pyautogui.FAILSAFE = False
    pyautogui.PAUSE = 0.02
    return pyautogui


def _unsupported_keys(pyautogui: Any, keys: list[str]) -> list[str]:
    # pyautogui silently skips key names its platform backend cannot send (for example
    # "win" on macOS or "volumeup" on X11), which turns "win+d" into a bare "d".
    mapping = getattr(getattr(pyautogui, "platformModule", None), "keyboardMapping", None)
    if not isinstance(mapping, dict):
        return []
    # pyautogui lowercases multi-character key names before looking them up.
    return [k for k in keys if mapping.get(k if len(k) == 1 else k.lower()) is None]


def _win_native_hotkey(keys: list[str]) -> None:
    user32: Any = cast(Any, ctypes).windll.user32
    codes = [VK_MAP[k.lower()] for k in keys]

    for vk in codes:
        scan = 0 if vk in MEDIA_VKS else user32.MapVirtualKeyW(vk, 0)
        flags = 0x0001 if vk in EXTENDED_VKS else 0
        user32.keybd_event(vk, scan, flags, 0)
        time.sleep(0.03)

    time.sleep(0.05)

    for vk in reversed(codes):
        scan = 0 if vk in MEDIA_VKS else user32.MapVirtualKeyW(vk, 0)
        flags = (0x0001 if vk in EXTENDED_VKS else 0) | 0x0002
        user32.keybd_event(vk, scan, flags, 0)
        time.sleep(0.02)


def _run_hotkey(payload: Any) -> None:
    # A list is portable: on macOS its "ctrl" is sent as "command", so ["ctrl", "t"] acts
    # as Cmd+T. An OS map ({"windows": [...], "darwin": [...], "linux": [...]}) is sent
    # exactly as written for the current OS, which is how a macOS shortcut that really
    # needs Control (Ctrl+C in a terminal, Ctrl+Tab in a browser) is expressed.
    if isinstance(payload, dict):
        os_keys = payload.get(OS_NAME)
        if os_keys is None:
            raise UnsupportedPlatformError(f"This shortcut has no key combination for {OS_NAME}")
        if not isinstance(os_keys, list) or not os_keys:
            raise ValueError(f"Hotkey payload for {OS_NAME} must be a list of key names")
        _send_keys([str(k) for k in os_keys], translate_ctrl=False)
        return
    if not isinstance(payload, list):
        raise ValueError("Hotkey payload must be a list of key names or an OS map")
    _send_keys([str(k) for k in payload], translate_ctrl=True)


def _send_keys(keys: list[str], *, translate_ctrl: bool) -> None:
    normalized = [k.lower() for k in keys]

    if OS_NAME == "windows":
        if set(normalized) == {"win", "shift", "s"}:
            cast(Any, os).startfile("ms-screenclip:")
            return

        if all(k in VK_MAP for k in normalized):
            _win_native_hotkey(normalized)
            return

    pyautogui = _get_pyautogui()
    translate = translate_ctrl and OS_NAME == "darwin"
    mapped = [("command" if translate and k.lower() == "ctrl" else k) for k in keys]
    if OS_NAME != "windows":
        missing = _unsupported_keys(pyautogui, mapped)
        if missing:
            raise UnsupportedPlatformError(
                f"Key(s) {', '.join(missing)} cannot be sent on this platform"
            )
    pyautogui.hotkey(*mapped)


def _open_url(payload: Any) -> None:
    if not isinstance(payload, str) or not payload.strip():
        raise ValueError("URL payload must be a non-empty string")
    url = payload.strip()
    parsed = urlparse(url)
    scheme = parsed.scheme.lower()
    if scheme not in ALLOWED_URL_SCHEMES:
        raise ValueError(f"Disallowed URL scheme: {scheme or 'none'}")
    if scheme in {"http", "https"} and not parsed.netloc:
        raise ValueError("HTTP(S) URL must include a host")
    if OS_NAME == "windows":
        cast(Any, os).startfile(url)
        return
    webbrowser.open(url)


def _open_windows_terminal() -> None:
    local_app_data = Path(os.environ.get("LOCALAPPDATA", ""))
    wt_alias = local_app_data / "Microsoft" / "WindowsApps" / "wt.exe"
    wt_bin = shutil.which("wt") or (str(wt_alias) if wt_alias.exists() else None)

    if wt_bin:
        try:
            creation_flags = getattr(subprocess, "CREATE_NEW_CONSOLE", 0)
            subprocess.Popen([wt_bin], creationflags=creation_flags)
            return
        except OSError:
            logger.debug("Failed launching Windows Terminal via %s", wt_bin, exc_info=True)

    for shell in ("pwsh.exe", "powershell.exe", "cmd.exe"):
        shell_bin = shutil.which(shell)
        if shell_bin:
            creation_flags = getattr(subprocess, "CREATE_NEW_CONSOLE", 0)
            subprocess.Popen([shell_bin], creationflags=creation_flags)
            return

    raise FileNotFoundError("No Windows terminal executable found")


def _resolve_windows_app(cmd: str) -> str:
    local_app_data = Path(os.environ.get("LOCALAPPDATA", ""))
    candidates = [
        local_app_data / "Programs" / cmd / f"{cmd.capitalize()}.exe",
        local_app_data / "Programs" / cmd.lower() / f"{cmd.capitalize()}.exe",
        local_app_data / "Microsoft" / "WindowsApps" / f"{cmd}.exe",
    ]
    for path in candidates:
        if path.exists():
            return str(path)

    found = shutil.which(cmd)
    return found if found else cmd


def _open_app(payload: Any) -> None:
    cmd = payload.get(OS_NAME) if isinstance(payload, dict) else payload
    if not isinstance(cmd, str) or not cmd:
        raise ValueError(f"No app command configured for OS: {OS_NAME}")

    if OS_NAME == "windows":
        if cmd.lower() in {"wt", "wt.exe", "terminal"}:
            _open_windows_terminal()
            return
        target = _resolve_windows_app(cmd)
        cast(Any, os).startfile(target)
    elif OS_NAME == "darwin":
        subprocess.Popen(["open", "-a", cmd])
    else:
        subprocess.Popen([cmd])


def _lock_screen(_: Any) -> None:
    if OS_NAME == "windows":
        cast(Any, ctypes).windll.user32.LockWorkStation()
    elif OS_NAME == "darwin":
        subprocess.Popen(["pmset", "displaysleepnow"])
    else:
        subprocess.Popen(["loginctl", "lock-session"])


def execute_action(
    action_type: ActionType,
    payload: Any,
    registry: dict[str, ButtonConfig],
) -> None:
    if action_type == "macro":
        if not isinstance(payload, list):
            raise ValueError("Macro payload must be a list of button IDs")
        errors: list[str] = []
        for target_id in payload:
            target = registry.get(target_id)
            if target is None:
                continue
            try:
                execute_action(target.type, target.payload, registry)
            except Exception as exc:
                errors.append(f"{target_id}: {exc}")
            time.sleep(0.5)
        if errors:
            raise RuntimeError("; ".join(errors))
        return

    handlers: dict[str, Any] = {
        "hotkey": _run_hotkey,
        "url": _open_url,
        "app": _open_app,
        "lock": _lock_screen,
    }
    handler = handlers.get(action_type)
    if handler is None:
        raise ValueError(f"Unsupported action type: {action_type}")
    handler(payload)
