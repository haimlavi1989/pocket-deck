import ctypes
import os
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from pocket_deck import actions
from pocket_deck.models import ButtonConfig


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
