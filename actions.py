import ctypes
import os
import platform
import shutil
import subprocess
import time
import webbrowser
from pathlib import Path
from typing import Any

OS_NAME = platform.system().lower()

VK_MAP: dict[str, int] = {
    "win": 0x5B,
    "winleft": 0x5B,
    "ctrl": 0x11,
    "shift": 0x10,
    "alt": 0x12,
    "d": 0x44,
    "h": 0x48,
    "s": 0x53,
    "tab": 0x09,
    "esc": 0x1B,
    "left": 0x25,
    "right": 0x27,
    "oem_period": 0xBE,
    ".": 0xBE,
}

EXTENDED_VKS = {0x5B, 0x25, 0x27}


def _get_pyautogui():
    import pyautogui

    pyautogui.FAILSAFE = False
    pyautogui.PAUSE = 0.02
    return pyautogui


def _win_native_hotkey(keys: list[str]) -> None:
    user32 = ctypes.windll.user32
    codes = [VK_MAP[k.lower()] for k in keys]

    for vk in codes:
        scan = user32.MapVirtualKeyW(vk, 0)
        flags = 0x0001 if vk in EXTENDED_VKS else 0
        user32.keybd_event(vk, scan, flags, 0)
        time.sleep(0.03)

    time.sleep(0.05)

    for vk in reversed(codes):
        scan = user32.MapVirtualKeyW(vk, 0)
        flags = (0x0001 if vk in EXTENDED_VKS else 0) | 0x0002
        user32.keybd_event(vk, scan, flags, 0)
        time.sleep(0.02)


def _run_hotkey(keys: list[str]) -> None:
    normalized = [k.lower() for k in keys]

    if OS_NAME == "windows":
        if set(normalized) == {"win", "shift", "s"}:
            os.startfile("ms-screenclip:")
            return

        if all(k in VK_MAP for k in normalized):
            _win_native_hotkey(normalized)
            return

    pyautogui = _get_pyautogui()
    mapped = [("command" if k == "ctrl" and OS_NAME == "darwin" else k) for k in keys]
    pyautogui.hotkey(*mapped)


def _open_url(url: str) -> None:
    if OS_NAME == "windows":
        os.startfile(url)
        return
    webbrowser.open(url)


def _resolve_windows_app(cmd: str) -> str:
    found = shutil.which(cmd)
    if found:
        return found

    local_app_data = Path(os.environ.get("LOCALAPPDATA", ""))
    candidates = [
        local_app_data / "Microsoft" / "WindowsApps" / f"{cmd}.exe",
        local_app_data / "Programs" / cmd / f"{cmd.capitalize()}.exe",
        local_app_data / "Programs" / cmd.lower() / f"{cmd.capitalize()}.exe",
    ]
    for path in candidates:
        if path.exists():
            return str(path)

    return cmd


def _open_app(payload: dict[str, str] | str) -> None:
    cmd = payload.get(OS_NAME) if isinstance(payload, dict) else payload
    if not cmd:
        raise ValueError(f"No app command configured for OS: {OS_NAME}")

    if OS_NAME == "windows":
        target = _resolve_windows_app(cmd)
        os.startfile(target)
    elif OS_NAME == "darwin":
        subprocess.Popen(["open", "-a", cmd])
    else:
        subprocess.Popen([cmd])


def _lock_screen(_: Any) -> None:
    if OS_NAME == "windows":
        ctypes.windll.user32.LockWorkStation()
    elif OS_NAME == "darwin":
        subprocess.Popen(["pmset", "displaysleepnow"])
    else:
        subprocess.Popen(["loginctl", "lock-session"])


def execute_action(action_type: str, payload: Any, registry: dict[str, dict]) -> None:
    if action_type == "macro":
        errors: list[str] = []
        for target_id in payload:
            target = registry.get(target_id)
            if not target:
                continue
            try:
                execute_action(target["type"], target["payload"], registry)
            except Exception as exc:
                errors.append(f"{target_id}: {exc}")
            time.sleep(0.5)
        if errors:
            raise RuntimeError("; ".join(errors))
        return

    handlers = {
        "hotkey": _run_hotkey,
        "url": _open_url,
        "app": _open_app,
        "lock": _lock_screen,
    }
    handler = handlers.get(action_type)
    if not handler:
        raise ValueError(f"Unsupported action type: {action_type}")
    handler(payload)