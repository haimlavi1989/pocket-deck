import json
import logging
import os
import sys
from importlib.resources import files
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from fastapi import HTTPException, Request
from pydantic import ValidationError

from pocket_deck import actions, security
from pocket_deck.models import ButtonConfig, DeckConfig

# --- models.py ---


@pytest.mark.parametrize(
    "bad_url",
    [
        "file:///C:/Windows/win.ini",
        "javascript:alert(1)",
        "C:\\Windows\\System32\\cmd.exe",
        "https://",
        "ms-settings:",
    ],
)
def test_models_reject_disallowed_url_schemes(bad_url: str) -> None:
    with pytest.raises(ValidationError):
        ButtonConfig.model_validate(
            {"id": "bad_url", "label": "Bad", "type": "url", "payload": bad_url}
        )


def test_models_accept_valid_http_and_ms_settings() -> None:
    web = ButtonConfig.model_validate(
        {"id": "web", "label": "Web", "type": "url", "payload": "https://github.com"}
    )
    settings = ButtonConfig.model_validate(
        {"id": "disp", "label": "Disp", "type": "url", "payload": "ms-settings:display"}
    )
    assert web.payload == "https://github.com"
    assert settings.payload == "ms-settings:display"


def test_models_reject_duplicates_reserved_profile_and_cycles() -> None:
    with pytest.raises(ValidationError):
        DeckConfig.model_validate(
            {
                "buttons": [
                    {"id": "dup", "label": "A", "type": "url", "payload": "https://a.test"}
                ],
                "profiles": {
                    "ide": {
                        "label": "IDE",
                        "buttons": [
                            {"id": "dup", "label": "B", "type": "url", "payload": "https://b.test"}
                        ],
                    }
                },
            }
        )

    with pytest.raises(ValidationError):
        DeckConfig.model_validate({"profiles": {"default": {"label": "DEFAULT", "buttons": []}}})

    with pytest.raises(ValidationError):
        DeckConfig.model_validate(
            {
                "buttons": [
                    {"id": "m1", "label": "A", "type": "macro", "payload": ["m2"]},
                    {"id": "m2", "label": "B", "type": "macro", "payload": ["m1"]},
                ]
            }
        )

    with pytest.raises(ValidationError):
        DeckConfig.model_validate(
            {"buttons": [{"id": "m1", "label": "A", "type": "macro", "payload": ["missing_id"]}]}
        )


def test_models_profile_resolution_and_language_validation() -> None:
    cfg = DeckConfig.model_validate(
        {
            "buttons": [{"id": "lang", "label": "Lang", "type": "language", "payload": "en"}],
            "profiles": {
                "ide": {
                    "label": "IDE",
                    "match_processes": ["cursor.exe"],
                    "preferred_language": "en",
                    "buttons": [],
                }
            },
        }
    )
    assert cfg.resolve_profile_id("Cursor.exe", "main.py") == "ide"
    assert cfg.resolve_profile_id("notepad.exe", "notes.txt") == "default"
    # Linux and macOS report process names without the .exe suffix.
    assert cfg.resolve_profile_id("cursor", "main.py") == "ide"
    assert cfg.resolve_profile_id("Cursor", "") == "ide"
    assert cfg.resolve_profile_id("cursorx", "main.py") == "default"

    with pytest.raises(ValidationError):
        ButtonConfig.model_validate(
            {"id": "bad_lang", "label": "L", "type": "language", "payload": ["en"]}
        )


# --- security.py ---


def test_token_generation_persistence_and_verification(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("POCKET_DECK_TOKEN", raising=False)
    token_file = tmp_path / ".pocket_deck_token"
    tm = security.TokenManager(token_file=token_file)

    generated = tm.get_or_create_token()
    assert len(generated) >= security.MIN_TOKEN_LENGTH
    assert token_file.exists()
    assert tm.get_or_create_token() == generated
    assert tm.verify_token(generated) is True
    assert tm.verify_token("x" * 32) is False
    assert tm.verify_token("") is False


# --- actions.py ---


def test_open_url_blocks_disallowed_schemes() -> None:
    with pytest.raises(ValueError, match="Disallowed URL scheme"):
        actions._open_url("file:///etc/passwd")

    with pytest.raises(ValueError, match="Disallowed URL scheme"):
        actions._open_url("javascript:alert(1)")


def test_hotkey_rejects_invalid_payload() -> None:
    with pytest.raises(ValueError, match="list of key names"):
        actions._run_hotkey("ctrl+c")


@patch("pocket_deck.actions.time.sleep")
@patch("pocket_deck.actions._open_url")
def test_macro_executes_targets_and_aggregates_errors(
    mock_open_url: MagicMock, mock_sleep: MagicMock
) -> None:
    registry = {
        "ok_btn": ButtonConfig(id="ok_btn", label="OK", type="url", payload="https://example.com"),
        "fail_btn": ButtonConfig(
            id="fail_btn", label="Fail", type="url", payload="https://fail.example"
        ),
    }

    def side_effect(url: str) -> None:
        if "fail" in url:
            raise OSError("boom")

    mock_open_url.side_effect = side_effect

    with pytest.raises(RuntimeError, match="fail_btn: boom"):
        actions.execute_action("macro", ["ok_btn", "fail_btn"], registry)

    assert mock_open_url.call_count == 2
    assert mock_sleep.call_count == 2


def test_token_enforces_min_length_and_permissions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tm = security.TokenManager(token_file=tmp_path / ".pocket_deck_token")
    monkeypatch.setenv("POCKET_DECK_TOKEN", "too-short")
    with pytest.raises(ValueError, match="at least 24"):
        tm.get_or_create_token()

    monkeypatch.delenv("POCKET_DECK_TOKEN", raising=False)
    tm.token_file.write_text("weak-token", encoding="utf-8")

    regenerated = tm.get_or_create_token()
    assert len(regenerated) >= security.MIN_TOKEN_LENGTH
    assert tm.token_file.read_text(encoding="utf-8").strip() == regenerated
    if os.name != "nt":
        assert (tm.token_file.stat().st_mode & 0o777) == 0o600


def test_failed_auth_and_csrf_attempts_logged_without_token_leak(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    valid_token = "s" * 32
    bad_token = "b" * 32
    monkeypatch.setenv("POCKET_DECK_TOKEN", valid_token)
    tm = security.TokenManager(token_file=tmp_path / ".pocket_deck_token")
    req = Request({"type": "http", "client": ("192.168.1.50", 12345)})

    with caplog.at_level(logging.WARNING, logger="pocket_deck.security"):
        with pytest.raises(HTTPException) as auth_exc:
            tm.require_auth(req, f"Bearer {bad_token}")
        assert auth_exc.value.status_code == 401

        with pytest.raises(HTTPException) as csrf_exc:
            tm.require_csrf_and_auth(req, f"Bearer {valid_token}", None)
        assert csrf_exc.value.status_code == 403

    assert "192.168.1.50" in caplog.text
    assert "invalid authentication token" in caplog.text
    assert "anti-CSRF" in caplog.text
    assert valid_token not in caplog.text
    assert bad_token not in caplog.text


def test_verify_token_handles_non_ascii_without_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("POCKET_DECK_TOKEN", "a" * 32)
    tm = security.TokenManager(token_file=tmp_path / ".pocket_deck_token")
    assert tm.verify_token("\u00e9" * 32) is False
    assert tm.verify_token("\u05d0" * 32) is False


def test_print_pairing_banner_validates_token_when_stdout_is_none(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("POCKET_DECK_TOKEN", "too-short")
    monkeypatch.setattr(sys, "stdout", None)
    tm = security.TokenManager(token_file=tmp_path / ".pocket_deck_token")
    with pytest.raises(ValueError, match="at least 24"):
        tm.print_pairing_banner("127.0.0.1")


def test_token_manager_caches_file_token_in_memory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("POCKET_DECK_TOKEN", raising=False)
    token_file = tmp_path / ".pocket_deck_token"
    tm = security.TokenManager(token_file=token_file)

    first = tm.get_or_create_token()
    token_file.unlink()
    assert tm.get_or_create_token() == first
    assert tm.verify_token(first) is True


def test_print_pairing_banner_outputs_url_and_qr_when_stdout_present(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from pocket_deck.security import TokenManager

    tm = TokenManager(token_file=tmp_path / ".token")
    tm.get_or_create_token()
    tm.print_pairing_banner("192.168.1.25", port=8000, version="4.0.0.dev0")

    out = capsys.readouterr().out
    assert "http://192.168.1.25:8000/?token=" in out
    assert "POCKET DECK v4.0.0.dev0" in out


def test_button_config_layout_validation() -> None:
    for layout_val in ("wide", "compact", None):
        btn = ButtonConfig.model_validate(
            {
                "id": "demo_btn",
                "label": "Demo",
                "type": "hotkey",
                "payload": ["ctrl", "c"],
                "layout": layout_val,
            }
        )
        assert btn.layout == layout_val

    with pytest.raises(ValidationError):
        ButtonConfig.model_validate(
            {
                "id": "bad_layout_btn",
                "label": "Bad",
                "type": "hotkey",
                "payload": ["ctrl", "c"],
                "layout": "tall",
            }
        )


def test_env_token_rejects_non_subprotocol_characters(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mgr = security.TokenManager(token_file=tmp_path / "token")
    monkeypatch.setenv("POCKET_DECK_TOKEN", "base64/token+with=invalid/chars1234")
    with pytest.raises(ValueError, match="URL/WebSocket-safe characters"):
        mgr.get_or_create_token()

    valid_token = "Valid_Token-1234.5678~abcd"
    monkeypatch.setenv("POCKET_DECK_TOKEN", valid_token)
    assert mgr.get_or_create_token() == valid_token


def test_cli_exits_with_code_2_on_invalid_env_token(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from pocket_deck import cli

    monkeypatch.setenv("POCKET_DECK_TOKEN", "invalid/base64+token=value123456")
    with pytest.raises(SystemExit) as exc_info:
        cli.main(["--config", str(tmp_path / "config.json"), "--token-file", str(tmp_path / "tok")])
    assert exc_info.value.code == 2
    captured = capsys.readouterr()
    assert "URL/WebSocket-safe characters" in captured.err


def test_button_config_hold_validation() -> None:
    from pocket_deck.models import ButtonConfig

    valid = ButtonConfig(
        id="tab_new",
        label="New Tab",
        type="hotkey",
        payload=["ctrl", "t"],
        hold_label="Reopen Tab",
        hold_type="hotkey",
        hold_payload=["ctrl", "shift", "t"],
    )
    assert valid.hold_label == "Reopen Tab"

    with pytest.raises(ValueError, match="hold_payload without hold_type"):
        ButtonConfig(
            id="bad_hold",
            label="Bad",
            type="hotkey",
            payload=["ctrl", "t"],
            hold_payload=["ctrl", "shift", "t"],
        )

    with pytest.raises(ValueError):
        ButtonConfig.model_validate(
            {
                "id": "extra_field",
                "label": "Extra",
                "type": "hotkey",
                "payload": ["ctrl", "t"],
                "unknown_field": True,
            }
        )


def test_registry_execute_hold_and_hold_only(monkeypatch: pytest.MonkeyPatch) -> None:
    import asyncio

    from pocket_deck import registry
    from pocket_deck.models import ButtonConfig, DeckConfig

    executed: list[tuple[str, object]] = []
    monkeypatch.setattr(
        registry,
        "execute_action",
        lambda action_type, payload, _buttons: executed.append((action_type, payload)),
    )

    cfg = DeckConfig(
        buttons=[
            ButtonConfig(
                id="dual_key",
                label="Dual",
                type="hotkey",
                payload=["ctrl", "t"],
                hold_label="Hold",
                hold_type="hotkey",
                hold_payload=["ctrl", "shift", "t"],
            ),
            ButtonConfig(
                id="safe_lock",
                label="Lock",
                type="lock",
                payload=None,
                hold_label="Confirm",
                hold_type="lock",
                hold_payload=None,
                hold_only=True,
            ),
        ]
    )
    cmd = registry.CommandRegistry()

    asyncio.run(cmd.execute("dual_key", cfg, mode="tap"))
    asyncio.run(cmd.execute("dual_key", cfg, mode="hold"))
    asyncio.run(cmd.execute("safe_lock", cfg, mode="tap"))
    asyncio.run(cmd.execute("safe_lock", cfg, mode="hold"))

    assert executed == [
        ("hotkey", ["ctrl", "t"]),
        ("hotkey", ["ctrl", "shift", "t"]),
        ("lock", None),
    ]


def test_bundled_profiles_match_linux_process_names() -> None:
    raw = files("pocket_deck").joinpath("default_config.json").read_text(encoding="utf-8")
    cfg = DeckConfig.model_validate(json.loads(raw))
    assert cfg.resolve_profile_id("firefox", "Inbox") == "browser"
    assert cfg.resolve_profile_id("chrome", "") == "browser"
    assert cfg.resolve_profile_id("code", "main.py") == "cursor"
    assert cfg.resolve_profile_id("firefox.exe", "Inbox") == "browser"


def test_profile_without_exe_suffix_matches_windows_process() -> None:
    cfg = DeckConfig.model_validate(
        {
            "buttons": [],
            "profiles": {"ide": {"label": "IDE", "match_processes": ["code"], "buttons": []}},
        }
    )
    assert cfg.resolve_profile_id("Code.exe", "") == "ide"


def _bundled_config() -> DeckConfig:
    raw = files("pocket_deck").joinpath("default_config.json").read_text(encoding="utf-8")
    return DeckConfig.model_validate(json.loads(raw))


def test_hotkey_accepts_os_map_and_rejects_bad_maps() -> None:
    ok = ButtonConfig.model_validate(
        {
            "id": "snip",
            "label": "Snip",
            "type": "hotkey",
            "payload": {"windows": ["win", "shift", "s"], "darwin": ["command", "shift", "4"]},
            "hold_type": "hotkey",
            "hold_payload": {"linux": ["printscreen"]},
        }
    )
    assert ok.payload == {"windows": ["win", "shift", "s"], "darwin": ["command", "shift", "4"]}

    bad_payloads: list[object] = [
        {},
        {"macos": ["command", "t"]},
        {"windows": []},
        {"windows": "ctrl+t"},
    ]
    for bad in bad_payloads:
        with pytest.raises(ValidationError):
            ButtonConfig.model_validate({"id": "b", "label": "B", "type": "hotkey", "payload": bad})

    with pytest.raises(ValidationError, match="requires a list payload"):
        ButtonConfig.model_validate(
            {"id": "m", "label": "M", "type": "macro", "payload": {"windows": ["x"]}}
        )


def test_bundled_defaults_send_no_windows_key_on_macos() -> None:
    cfg = _bundled_config()
    hotkeys = [b for b in cfg.all_buttons().values() if b.type == "hotkey"]
    audio_ids = {b.id for b in cfg.audio_bar}
    for btn in hotkeys:
        if btn.id in audio_ids:
            continue  # handled by the audio and media backends, not by key presses
        darwin = btn.payload.get("darwin") if isinstance(btn.payload, dict) else btn.payload
        if darwin is not None:
            assert isinstance(darwin, list)
            assert "win" not in [k.lower() for k in darwin], btn.id


def test_bundled_macos_keys_exist_in_pyautogui_macos_mapping() -> None:
    import importlib.util
    import re

    spec = importlib.util.find_spec("pyautogui")
    if spec is None or not spec.submodule_search_locations:
        pytest.skip("pyautogui is not installed")
    source = Path(next(iter(spec.submodule_search_locations)), "_pyautogui_osx.py")
    if not source.exists():
        pytest.skip("pyautogui macOS backend source not found")
    block = source.read_text(encoding="utf-8").split("keyboardMapping.update({", 1)[1]
    block = block.split("\n})", 1)[0]
    mac_keys = set(re.findall(r"^\s+'((?:[^'\\]|\\.)+)':", block, flags=re.MULTILINE))

    cfg = _bundled_config()
    audio_ids = {b.id for b in cfg.audio_bar}
    for btn in cfg.all_buttons().values():
        if btn.type != "hotkey" or btn.id in audio_ids:
            continue
        if isinstance(btn.payload, dict):
            keys = btn.payload.get("darwin")
        else:
            keys = ["command" if str(k).lower() == "ctrl" else k for k in btn.payload or []]
        for key in keys or []:
            assert str(key).lower() in mac_keys, f"{btn.id}: {key}"


def test_bundled_profiles_match_macos_and_more_linux_apps() -> None:
    cfg = _bundled_config()
    assert cfg.resolve_profile_id("Google Chrome", "") == "browser"
    assert cfg.resolve_profile_id("Safari", "") == "browser"
    assert cfg.resolve_profile_id("chromium", "") == "browser"
    assert cfg.resolve_profile_id("Code", "") == "cursor"
    assert cfg.resolve_profile_id("codium", "") == "cursor"
    assert cfg.resolve_profile_id("Terminal", "") == "terminal"
    assert cfg.resolve_profile_id("iTerm2", "") == "terminal"
    assert cfg.resolve_profile_id("gnome-terminal-server", "") == "terminal"
    assert cfg.resolve_profile_id("konsole", "") == "terminal"
