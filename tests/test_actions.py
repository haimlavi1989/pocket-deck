import builtins
import ctypes
import os
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from pocket_deck import actions
from pocket_deck.backends.protocols import UnsupportedPlatformError
from pocket_deck.models import ButtonConfig


def _fake_pyautogui(keyboard_mapping: dict[str, object]) -> MagicMock:
    fake = MagicMock()
    fake.platformModule = SimpleNamespace(keyboardMapping=keyboard_mapping)
    return fake


def _block_pyautogui_import(monkeypatch: pytest.MonkeyPatch, error: BaseException) -> None:
    real_import = builtins.__import__

    def fake_import(name: str, *args: object, **kwargs: object) -> object:
        if name == "pyautogui":
            raise error
        return real_import(name, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.delitem(__import__("sys").modules, "pyautogui", raising=False)
    monkeypatch.setattr(builtins, "__import__", fake_import)


@pytest.mark.parametrize(
    ("url", "match"),
    [
        ("   ", "non-empty string"),
        ("file:///etc/passwd", "Disallowed URL scheme"),
        ("https://", "must include a host"),
    ],
)
def test_open_url_rejects_invalid_or_disallowed_targets(url: str, match: str) -> None:
    with pytest.raises(ValueError, match=match):
        actions._open_url(url)


def test_open_url_uses_startfile_on_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(actions, "OS_NAME", "windows")
    fake_startfile = MagicMock()
    monkeypatch.setattr(os, "startfile", fake_startfile, raising=False)

    actions._open_url("ms-settings:sound")

    fake_startfile.assert_called_once_with("ms-settings:sound")


def test_open_url_uses_webbrowser_on_non_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(actions, "OS_NAME", "linux")
    with patch("pocket_deck.actions.webbrowser.open") as mock_browser:
        actions._open_url("https://example.com")

    mock_browser.assert_called_once_with("https://example.com")


def test_run_hotkey_windows_screenclip(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(actions, "OS_NAME", "windows")
    fake_startfile = MagicMock()
    monkeypatch.setattr(os, "startfile", fake_startfile, raising=False)

    actions._run_hotkey(["Win", "Shift", "S"])

    fake_startfile.assert_called_once_with("ms-screenclip:")


def test_run_hotkey_windows_native_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(actions, "OS_NAME", "windows")
    monkeypatch.setattr(time, "sleep", lambda _: None)
    fake_user32 = MagicMock()
    fake_user32.MapVirtualKeyW.return_value = 42
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(user32=fake_user32), raising=False)

    actions._run_hotkey(["ctrl", "c"])

    assert fake_user32.keybd_event.call_count == 4


def test_run_hotkey_maps_ctrl_to_command_on_macos(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(actions, "OS_NAME", "darwin")
    fake_pyauto = MagicMock()
    monkeypatch.setattr(actions, "_get_pyautogui", lambda: fake_pyauto)

    actions._run_hotkey(["ctrl", "k"])

    fake_pyauto.hotkey.assert_called_once_with("command", "k")


def test_open_app_rejects_missing_os_entry(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(actions, "OS_NAME", "linux")
    with pytest.raises(ValueError, match="No app command configured"):
        actions._open_app({"windows": "notepad"})


def test_open_app_resolves_windows_install_dir_and_starts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(actions, "OS_NAME", "windows")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    app_exe = tmp_path / "Programs" / "cursor" / "Cursor.exe"
    app_exe.parent.mkdir(parents=True)
    app_exe.write_text("", encoding="utf-8")
    fake_startfile = MagicMock()
    monkeypatch.setattr(os, "startfile", fake_startfile, raising=False)

    assert actions._resolve_windows_app("cursor") == str(app_exe)
    actions._open_app("cursor")
    fake_startfile.assert_called_once_with(str(app_exe))


def test_open_windows_terminal_prefers_available_shell(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(actions, "OS_NAME", "windows")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    with (
        patch(
            "pocket_deck.actions.shutil.which",
            side_effect=lambda name: "/bin/pwsh" if name == "pwsh.exe" else None,
        ),
        patch("pocket_deck.actions.subprocess.Popen") as mock_popen,
    ):
        actions._open_app("terminal")

    assert mock_popen.call_args.args[0] == ["/bin/pwsh"]


def test_open_windows_terminal_raises_when_no_shell_found(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(actions, "OS_NAME", "windows")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    with patch("pocket_deck.actions.shutil.which", return_value=None):
        with pytest.raises(FileNotFoundError, match="No Windows terminal"):
            actions._open_windows_terminal()


@pytest.mark.parametrize(
    ("os_name", "expected_cmd"),
    [
        ("darwin", ["pmset", "displaysleepnow"]),
        ("linux", ["loginctl", "lock-session"]),
    ],
)
def test_lock_screen_posix(
    os_name: str, expected_cmd: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(actions, "OS_NAME", os_name)
    with patch("pocket_deck.actions.subprocess.Popen") as mock_popen:
        actions._lock_screen(None)

    mock_popen.assert_called_once_with(expected_cmd)


def test_lock_screen_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(actions, "OS_NAME", "windows")
    fake_user32 = MagicMock()
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(user32=fake_user32), raising=False)

    actions._lock_screen(None)

    fake_user32.LockWorkStation.assert_called_once()


def test_execute_action_skips_missing_macro_target_and_runs_valid_target(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(actions, "OS_NAME", "linux")
    monkeypatch.setattr(time, "sleep", lambda _: None)
    btn = ButtonConfig(id="ok", label="OK", type="url", payload="https://example.com")

    with patch("pocket_deck.actions.webbrowser.open") as mock_browser:
        actions.execute_action("macro", ["missing_id", "ok"], {"ok": btn})

    mock_browser.assert_called_once_with("https://example.com")


def test_execute_action_rejects_bad_macro_or_unsupported_type() -> None:
    with pytest.raises(ValueError, match="list of button IDs"):
        actions.execute_action("macro", "not-a-list", {})

    with pytest.raises(ValueError, match="Unsupported action type"):
        actions.execute_action("language", None, {})


@pytest.mark.parametrize(
    "error",
    [
        SystemExit("NOTE: You must install tkinter on Linux to use MouseInfo."),
        KeyError("DISPLAY"),
        ImportError("No module named 'Xlib'"),
    ],
)
def test_get_pyautogui_turns_load_failures_into_unsupported(
    error: BaseException, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(actions, "OS_NAME", "linux")
    _block_pyautogui_import(monkeypatch, error)

    with pytest.raises(UnsupportedPlatformError, match="X11 session"):
        actions._run_hotkey(["ctrl", "t"])


@pytest.mark.parametrize(
    ("os_name", "keys", "missing"),
    [
        ("darwin", ["win", "d"], "win"),
        ("linux", ["volumeup"], "volumeup"),
        ("linux", ["ctrl", "PlayPause"], "PlayPause"),
    ],
)
def test_run_hotkey_rejects_keys_the_platform_cannot_send(
    os_name: str, keys: list[str], missing: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(actions, "OS_NAME", os_name)
    fake = _fake_pyautogui({"ctrl": 37, "command": 55, "d": 2, "win": None, "volumeup": None})
    monkeypatch.setattr(actions, "_get_pyautogui", lambda: fake)

    with pytest.raises(UnsupportedPlatformError, match=f"Key\\(s\\) {missing} cannot be sent"):
        actions._run_hotkey(keys)

    fake.hotkey.assert_not_called()


def test_run_hotkey_sends_fully_mapped_keys_off_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(actions, "OS_NAME", "linux")
    fake = _fake_pyautogui({"ctrl": 37, "shift": 50, "p": 33, "P": 33})
    monkeypatch.setattr(actions, "_get_pyautogui", lambda: fake)

    actions._run_hotkey(["Ctrl", "Shift", "P"])

    fake.hotkey.assert_called_once_with("Ctrl", "Shift", "P")


def test_run_hotkey_windows_fallback_does_not_check_key_mapping(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(actions, "OS_NAME", "windows")
    fake = _fake_pyautogui({"volumeup": None})
    monkeypatch.setattr(actions, "_get_pyautogui", lambda: fake)

    actions._run_hotkey(["volumeup"])

    fake.hotkey.assert_called_once_with("volumeup")


def test_run_hotkey_os_map_sends_keys_as_written_on_macos(monkeypatch: pytest.MonkeyPatch) -> None:
    # An OS map is literal: a macOS shortcut that really needs Control (Ctrl+C in a
    # terminal) must not be turned into Command+C, which is Copy.
    monkeypatch.setattr(actions, "OS_NAME", "darwin")
    fake = _fake_pyautogui({"ctrl": 59, "command": 55, "c": 8})
    monkeypatch.setattr(actions, "_get_pyautogui", lambda: fake)

    actions._run_hotkey({"windows": ["ctrl", "c"], "darwin": ["ctrl", "c"]})

    fake.hotkey.assert_called_once_with("ctrl", "c")


def test_run_hotkey_os_map_picks_the_current_os(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(actions, "OS_NAME", "linux")
    fake = _fake_pyautogui({"ctrl": 37, "pagedown": 117, "command": None})
    monkeypatch.setattr(actions, "_get_pyautogui", lambda: fake)

    actions._run_hotkey({"darwin": ["command", "]"], "linux": ["ctrl", "pagedown"]})

    fake.hotkey.assert_called_once_with("ctrl", "pagedown")


def test_run_hotkey_os_map_uses_native_path_on_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(actions, "OS_NAME", "windows")
    native = MagicMock()
    monkeypatch.setattr(actions, "_win_native_hotkey", native)

    actions._run_hotkey({"windows": ["Win", "D"], "linux": ["win", "d"]})

    native.assert_called_once_with(["win", "d"])


def test_run_hotkey_os_map_without_current_os_is_unsupported(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(actions, "OS_NAME", "darwin")
    fake = _fake_pyautogui({})
    monkeypatch.setattr(actions, "_get_pyautogui", lambda: fake)

    with pytest.raises(UnsupportedPlatformError, match="no key combination for darwin"):
        actions._run_hotkey({"windows": ["win", "h"]})

    fake.hotkey.assert_not_called()
