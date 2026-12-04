import ctypes
import platform
import subprocess
import time
import webbrowser
from typing import Any

OS_NAME = platform.system().lower()


def _get_pyautogui():
    import pyautogui

    pyautogui.FAILSAFE = False
    pyautogui.PAUSE = 0.01
    return pyautogui


def _run_hotkey(keys: list[str]) -> None:
    pyautogui = _get_pyautogui()
    mapped = [("command" if k == "ctrl" and OS_NAME == "darwin" else k) for k in keys]
    pyautogui.hotkey(*mapped)


def _open_url(url: str) -> None:
    webbrowser.open(url)


def _open_app(payload: dict[str, str] | str) -> None:
    cmd = payload.get(OS_NAME) if isinstance(payload, dict) else payload
    if not cmd:
        raise ValueError(f"No app command configured for OS: {OS_NAME}")
    if OS_NAME == "windows":
        subprocess.Popen(cmd, shell=True)
    elif OS_NAME == "darwin":
        subprocess.Popen(["open", "-a", cmd])
    else:
        subprocess.Popen([cmd])


def _paste_snippet(text: str) -> None:
    import pyperclip

    pyautogui = _get_pyautogui()
    pyperclip.copy(text)
    time.sleep(0.05)
    pyautogui.hotkey("command" if OS_NAME == "darwin" else "ctrl", "v")


def _lock_screen(_: Any) -> None:
    if OS_NAME == "windows":
        ctypes.windll.user32.LockWorkStation()
    elif OS_NAME == "darwin":
        subprocess.Popen(["pmset", "displaysleepnow"])
    else:
        subprocess.Popen(["loginctl", "lock-session"])


def set_volume(level: int) -> None:
    clamped = max(0, min(100, int(level)))
    if OS_NAME == "darwin":
        subprocess.Popen(["osascript", "-e", f"set volume output volume {clamped}"])
        return

    pyautogui = _get_pyautogui()
    pyautogui.press("volumedown", presses=50)
    steps = round(clamped / 2)
    if steps > 0:
        pyautogui.press("volumeup", presses=steps)


def execute_action(action_type: str, payload: Any, registry: dict[str, dict]) -> None:
    if action_type == "macro":
        for target_id in payload:
            target = registry.get(target_id)
            if target:
                execute_action(target["type"], target["payload"], registry)
                time.sleep(0.35)
        return

    handlers = {
        "hotkey": _run_hotkey,
        "url": _open_url,
        "app": _open_app,
        "snippet": _paste_snippet,
        "lock": _lock_screen,
    }
    handler = handlers.get(action_type)
    if not handler:
        raise ValueError(f"Unsupported action type: {action_type}")
    handler(payload)