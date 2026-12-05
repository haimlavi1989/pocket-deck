import asyncio
import json
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import WebSocket
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from pocket_deck import server

TEST_TOKEN = "local-unit-test-token-value"
AUTH_HEADERS = {
    "Authorization": f"Bearer {TEST_TOKEN}",
    "X-PocketDeck-Client": "1",
}

FIXTURE_CONFIG: dict[str, Any] = {
    "grid": {"cols": 4, "rows": 3},
    "audio_bar": [
        {
            "id": "vol_mute",
            "label": "Mute",
            "icon": "volume-x",
            "type": "hotkey",
            "payload": ["volumemute"],
        }
    ],
    "buttons": [
        {
            "id": "open_docs",
            "label": "Docs",
            "sublabel": "WEB",
            "icon": "book-open",
            "color": "#38bdf8",
            "type": "url",
            "payload": "https://example.com",
        }
    ],
    "profiles": {
        "cursor": {
            "label": "CURSOR",
            "match_processes": ["cursor.exe"],
            "preferred_language": "en",
            "buttons": [
                {
                    "id": "ide_palette",
                    "label": "Palette",
                    "icon": "command",
                    "color": "#10b981",
                    "type": "hotkey",
                    "payload": ["ctrl", "shift", "p"],
                }
            ],
        }
    },
}


@pytest.fixture(scope="module", autouse=True)
def _isolate_server_environment(tmp_path_factory: pytest.TempPathFactory) -> Iterator[None]:
    cfg_path = tmp_path_factory.mktemp("cfg") / "config.json"
    cfg_path.write_text(json.dumps(FIXTURE_CONFIG), encoding="utf-8")

    mock_audio = MagicMock()
    mock_audio.get_state.return_value = {
        "volume": 65,
        "muted": False,
        "mic_muted": False,
        "output_device": "Speakers",
    }
    mock_audio.set_volume.side_effect = lambda level: {
        "volume": level,
        "muted": False,
        "mic_muted": False,
        "output_device": "Speakers",
    }
    mock_audio.toggle_mute.return_value = {
        "volume": 65,
        "muted": True,
        "mic_muted": False,
        "output_device": "Speakers",
    }
    mock_audio.step_volume.return_value = {
        "volume": 70,
        "muted": False,
        "mic_muted": False,
        "output_device": "Speakers",
    }
    mock_audio.toggle_mic_mute.return_value = {
        "volume": 65,
        "muted": False,
        "mic_muted": True,
        "output_device": "Speakers",
    }
    mock_audio.cycle_output_device.return_value = {
        "volume": 65,
        "muted": False,
        "mic_muted": False,
        "output_device": "Headphones",
    }

    mock_media = MagicMock()
    mock_media.get_state = AsyncMock(
        return_value={"is_playing": False, "status": "paused", "title": "", "has_session": False}
    )
    mock_media.toggle_play_pause = AsyncMock(
        return_value={"is_playing": True, "status": "playing", "title": "Demo", "has_session": True}
    )
    mock_media.next_track = AsyncMock(
        return_value={"is_playing": True, "status": "playing", "title": "Next", "has_session": True}
    )
    mock_media.prev_track = AsyncMock(
        return_value={"is_playing": True, "status": "playing", "title": "Prev", "has_session": True}
    )

    mock_monitor = MagicMock()
    mock_monitor.get_telemetry.return_value = {"cpu_percent": 18, "ram_percent": 44}
    mock_monitor.get_foreground_app.return_value = {"process": "", "title": ""}

    mock_language = MagicMock()
    mock_language.get_state.return_value = {"current": "EN", "layouts": ["EN", "HE"]}
    mock_language.cycle_language.return_value = {"current": "HE", "layouts": ["EN", "HE"]}
    mock_language.set_language.side_effect = lambda code: {
        "current": code.upper(),
        "layouts": ["EN", "HE"],
    }

    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("POCKET_DECK_TOKEN", TEST_TOKEN)
        mp.setattr(server, "CONFIG_PATH", cfg_path)
        mp.setattr(server, "_config_cache", None)
        mp.setattr(server, "audio", mock_audio)
        mp.setattr(server, "media", mock_media)
        mp.setattr(server, "monitor", mock_monitor)
        mp.setattr(server, "language", mock_language)
        yield


@pytest.fixture(scope="module")
def client() -> Iterator[TestClient]:
    with TestClient(server.app) as test_client:
        yield test_client


def test_unauthenticated_requests_rejected(client: TestClient) -> None:
    assert client.get("/api/config").status_code == 401
    assert client.get("/api/state").status_code == 401
    assert client.post("/api/trigger/open_docs").status_code == 401


def test_csrf_header_enforced_on_mutations(client: TestClient) -> None:
    bearer_only = {"Authorization": f"Bearer {TEST_TOKEN}"}
    res = client.post("/api/trigger/open_docs", headers=bearer_only)
    assert res.status_code == 403


def test_authenticated_config_state_and_telemetry(client: TestClient) -> None:
    cfg_res = client.get("/api/config", headers=AUTH_HEADERS)
    assert cfg_res.status_code == 200
    cfg_body = cfg_res.json()
    assert [b["id"] for b in cfg_body["buttons"]] == ["open_docs"]
    assert "cursor" in cfg_body["profiles"]

    state_res = client.get("/api/state", headers=AUTH_HEADERS)
    assert state_res.status_code == 200
    st = state_res.json()
    assert st["version"] == server.APP_VERSION
    assert st["telemetry"] == {"cpu_percent": 18, "ram_percent": 44}
    assert st["language"]["current"] == "EN"


def test_profile_manual_override_and_invalid_profile(client: TestClient) -> None:
    pin_res = client.post("/api/context/profile/cursor", headers=AUTH_HEADERS)
    assert pin_res.status_code == 200
    assert pin_res.json()["context"]["mode"] == "manual"
    assert pin_res.json()["context"]["active_profile"] == "cursor"

    auto_res = client.post("/api/context/profile/auto", headers=AUTH_HEADERS)
    assert auto_res.status_code == 200
    assert auto_res.json()["context"]["mode"] == "auto"

    bad_res = client.post("/api/context/profile/unknown_app", headers=AUTH_HEADERS)
    assert bad_res.status_code == 404


def test_manual_pin_not_overwritten_by_foreground_poll() -> None:
    cfg = server.load_config()
    prev_ctx = dict(server.state["context"])
    try:
        server.state["context"].update({"mode": "manual", "active_profile": "default"})
        _, pref_lang = server._apply_foreground_context(
            cfg, {"process": "cursor.exe", "title": "server.py"}
        )
        assert server.state["context"]["mode"] == "manual"
        assert server.state["context"]["active_profile"] == "default"
        assert pref_lang is None
    finally:
        server.state["context"].clear()
        server.state["context"].update(prev_ctx)


def test_config_reload_keeps_cache_when_file_corrupted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    temp_cfg = tmp_path / "config.json"
    temp_cfg.write_text(json.dumps(FIXTURE_CONFIG), encoding="utf-8")
    monkeypatch.setattr(server, "CONFIG_PATH", temp_cfg)
    monkeypatch.setattr(server, "_config_cache", None)

    loaded = server.load_config(fallback_to_cache=True)
    assert loaded.buttons[0].id == "open_docs"

    temp_cfg.write_text("{broken-json", encoding="utf-8")
    fallback = server.load_config(fallback_to_cache=True)
    assert fallback.buttons[0].id == "open_docs"

    with pytest.raises(json.JSONDecodeError):
        server.load_config(fallback_to_cache=False)


def test_broadcast_drops_slow_client_without_blocking_fast_client(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(server, "WS_SEND_TIMEOUT_SEC", 0.05)

    fast_ws = MagicMock(spec=WebSocket)
    fast_ws.send_text = AsyncMock(return_value=None)

    async def slow_send(_: str) -> None:
        await asyncio.sleep(0.3)

    slow_ws = MagicMock(spec=WebSocket)
    slow_ws.send_text = AsyncMock(side_effect=slow_send)

    server.clients.add(fast_ws)
    server.clients.add(slow_ws)
    try:
        asyncio.run(server.broadcast_state())
        assert fast_ws.send_text.await_count == 1
        assert fast_ws in server.clients
        assert slow_ws not in server.clients
    finally:
        server.clients.discard(fast_ws)
        server.clients.discard(slow_ws)


def test_websocket_authentication(client: TestClient) -> None:
    with pytest.raises(WebSocketDisconnect) as exc_info:
        with client.websocket_connect("/ws?token=wrong-token") as ws:
            ws.receive_text()
    assert exc_info.value.code == 1008

    with client.websocket_connect(f"/ws?token={TEST_TOKEN}") as ws:
        msg = ws.receive_json()
        assert msg["type"] == "state"


def test_unknown_button_404(client: TestClient) -> None:
    res = client.post("/api/trigger/does_not_exist", headers=AUTH_HEADERS)
    assert res.status_code == 404


@patch("pocket_deck.registry.execute_action")
def test_valid_button_dispatched(mock_exec: MagicMock, client: TestClient) -> None:
    res = client.post("/api/trigger/open_docs", headers=AUTH_HEADERS)
    assert res.status_code == 200
    mock_exec.assert_called_once()


def test_hardware_audio_media_and_language_commands(client: TestClient) -> None:
    vol_res = client.post("/api/volume/42", headers=AUTH_HEADERS)
    assert vol_res.status_code == 200
    assert vol_res.json()["audio"]["volume"] == 42

    assert client.post("/api/volume/150", headers=AUTH_HEADERS).status_code == 400
    assert client.post("/api/audio/mic-mute", headers=AUTH_HEADERS).status_code == 200
    assert client.post("/api/audio/switch-output", headers=AUTH_HEADERS).status_code == 200
    assert client.post("/api/trigger/media_play", headers=AUTH_HEADERS).status_code == 200

    lang_res = client.post("/api/language/cycle", headers=AUTH_HEADERS)
    assert lang_res.status_code == 200
    assert lang_res.json()["language"]["current"] == "HE"


@patch("pocket_deck.registry.execute_action", side_effect=RuntimeError("sensitive-internal-detail"))
def test_trigger_unexpected_error_hides_internal_details(_: MagicMock, client: TestClient) -> None:
    res = client.post("/api/trigger/open_docs", headers=AUTH_HEADERS)
    assert res.status_code == 500
    assert res.json()["detail"] == "Internal action execution error"
    assert "sensitive-internal-detail" not in res.text


def test_non_ascii_http_and_websocket_tokens_rejected_cleanly(client: TestClient) -> None:
    latin1_bearer = f"Bearer {'é' * 32}".encode("latin-1")
    res = client.get("/api/state", headers={b"authorization": latin1_bearer})
    assert res.status_code == 401

    with pytest.raises(WebSocketDisconnect) as exc_info:
        with client.websocket_connect(f"/ws?token={'א' * 32}") as ws:
            ws.receive_text()
    assert exc_info.value.code == 1008


def test_lifespan_fails_fast_on_short_env_token_even_without_stdout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("POCKET_DECK_TOKEN", "too-short")
    monkeypatch.setattr(sys, "stdout", None)
    with pytest.raises(ValueError, match="at least 24"):
        with TestClient(server.app):
            pass
