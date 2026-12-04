from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from starlette.websockets import WebSocketDisconnect

from models import DeckConfig
from server import app

TEST_TOKEN = "principal-engineer-secret-token-32bytes"
AUTH_HEADERS = {
    "Authorization": f"Bearer {TEST_TOKEN}",
    "X-PocketDeck-Client": "1",
}


@pytest.fixture(autouse=True)
def _set_test_token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("POCKET_DECK_TOKEN", TEST_TOKEN)


client = TestClient(app)


def test_unauthenticated_requests_rejected() -> None:
    assert client.get("/api/config").status_code == 401
    assert client.get("/api/state").status_code == 401
    assert client.post("/api/trigger/open_gemini").status_code == 401


def test_csrf_header_enforced_on_mutations() -> None:
    bearer_only = {"Authorization": f"Bearer {TEST_TOKEN}"}
    res = client.post("/api/trigger/open_gemini", headers=bearer_only)
    assert res.status_code == 403


def test_authenticated_config_and_state() -> None:
    cfg_res = client.get("/api/config", headers=AUTH_HEADERS)
    assert cfg_res.status_code == 200
    assert len(cfg_res.json()["buttons"]) == 20

    state_res = client.get("/api/state", headers=AUTH_HEADERS)
    assert state_res.status_code == 200
    assert "audio" in state_res.json()
    assert "media" in state_res.json()


def test_websocket_authentication() -> None:
    with pytest.raises(WebSocketDisconnect) as exc_info:
        with client.websocket_connect("/ws?token=wrong-token") as ws:
            ws.receive_text()
    assert exc_info.value.code == 1008

    with client.websocket_connect(f"/ws?token={TEST_TOKEN}") as ws:
        msg = ws.receive_json()
        assert msg["type"] == "state"


def test_unknown_button_404() -> None:
    res = client.post("/api/trigger/does_not_exist", headers=AUTH_HEADERS)
    assert res.status_code == 404


@patch("registry.execute_action")
def test_valid_button_dispatched(mock_exec: MagicMock) -> None:
    res = client.post("/api/trigger/open_gemini", headers=AUTH_HEADERS)
    assert res.status_code == 200
    mock_exec.assert_called_once()


def test_hardware_audio_and_media_commands() -> None:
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