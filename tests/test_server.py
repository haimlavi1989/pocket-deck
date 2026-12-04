from collections.abc import Iterator
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from starlette.websockets import WebSocketDisconnect

import server
from models import DeckConfig

TEST_TOKEN = "principal-engineer-secret-token-32bytes"
AUTH_HEADERS = {
    "Authorization": f"Bearer {TEST_TOKEN}",
    "X-PocketDeck-Client": "1",
}


@pytest.fixture(scope="module", autouse=True)
def _mock_hardware_backends() -> Iterator[None]:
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
    assert client.post("/api/trigger/open_gemini").status_code == 401


def test_csrf_header_enforced_on_mutations(client: TestClient) -> None:
    bearer_only = {"Authorization": f"Bearer {TEST_TOKEN}"}
    res = client.post("/api/trigger/open_gemini", headers=bearer_only)
    assert res.status_code == 403


def test_authenticated_config_state_and_telemetry(client: TestClient) -> None:
    cfg_res = client.get("/api/config", headers=AUTH_HEADERS)
    assert cfg_res.status_code == 200
    cfg_body = cfg_res.json()
    assert len(cfg_body["buttons"]) == 20
    assert "cursor" in cfg_body["profiles"]

    state_res = client.get("/api/state", headers=AUTH_HEADERS)
    assert state_res.status_code == 200
    st = state_res.json()
    assert "audio" in st
    assert "media" in st
    assert st["telemetry"]["cpu_percent"] == 18
    assert st["telemetry"]["ram_percent"] == 44
    assert "active_profile" in st["context"]


def test_profile_matching_and_manual_override(client: TestClient) -> None:
    cfg = DeckConfig.model_validate(
        {
            "buttons": [
                {"id": "b1", "label": "Home", "type": "url", "payload": "https://example.com"}
            ],
            "profiles": {
                "ide": {
                    "label": "IDE",
                    "match_processes": ["cursor.exe"],
                    "buttons": [
                        {
                            "id": "b2",
                            "label": "Palette",
                            "type": "hotkey",
                            "payload": ["ctrl", "shift", "p"],
                        }
                    ],
                }
            },
        }
    )
    assert cfg.resolve_profile_id("Cursor.exe", "server.py - Cursor") == "ide"
    assert cfg.resolve_profile_id("notepad.exe", "notes.txt") == "default"

    pin_res = client.post("/api/context/profile/cursor", headers=AUTH_HEADERS)
    assert pin_res.status_code == 200
    assert pin_res.json()["context"]["mode"] == "manual"
    assert pin_res.json()["context"]["active_profile"] == "cursor"

    auto_res = client.post("/api/context/profile/auto", headers=AUTH_HEADERS)
    assert auto_res.status_code == 200
    assert auto_res.json()["context"]["mode"] == "auto"

    bad_res = client.post("/api/context/profile/unknown_app", headers=AUTH_HEADERS)
    assert bad_res.status_code == 404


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


@patch("registry.execute_action")
def test_valid_button_dispatched(mock_exec: MagicMock, client: TestClient) -> None:
    res = client.post("/api/trigger/open_gemini", headers=AUTH_HEADERS)
    assert res.status_code == 200
    mock_exec.assert_called_once()


def test_hardware_audio_and_media_commands(client: TestClient) -> None:
    vol_res = client.post("/api/volume/42", headers=AUTH_HEADERS)
    assert vol_res.status_code == 200
    assert vol_res.json()["audio"]["volume"] == 42

    assert client.post("/api/audio/mic-mute", headers=AUTH_HEADERS).status_code == 200
    assert client.post("/api/audio/switch-output", headers=AUTH_HEADERS).status_code == 200
    assert client.post("/api/trigger/media_play", headers=AUTH_HEADERS).status_code == 200


def test_pydantic_rejects_invalid_color_and_cyclic_macros() -> None:
    with pytest.raises(ValidationError):
        DeckConfig.model_validate(
            {
                "buttons": [
                    {
                        "id": "bad_color",
                        "label": "Test",
                        "color": "not-a-hex",
                        "type": "url",
                        "payload": "https://example.com",
                    }
                ]
            }
        )

    with pytest.raises(ValidationError):
        DeckConfig.model_validate(
            {
                "buttons": [
                    {"id": "macro_a", "label": "A", "type": "macro", "payload": ["macro_b"]},
                    {"id": "macro_b", "label": "B", "type": "macro", "payload": ["macro_a"]},
                ]
            }
        )
def test_language_cycle_endpoint(client: TestClient) -> None:
    res = client.post("/api/language/cycle", headers=AUTH_HEADERS)
    assert res.status_code == 200
    assert res.json()["language"]["current"] == "HE"        