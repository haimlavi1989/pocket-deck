from unittest.mock import patch

from fastapi.testclient import TestClient

from server import app

client = TestClient(app)


def test_get_config():
    res = client.get("/api/config")
    assert res.status_code == 200
    assert len(res.json()["buttons"]) == 16


def test_get_state():
    res = client.get("/api/state")
    assert res.status_code == 200
    body = res.json()
    assert "audio" in body
    assert "clipboard" in body


def test_unknown_button_404():
    assert client.post("/api/trigger/unknown").status_code == 404


@patch("server.execute_action")
def test_valid_button(mock_exec):
    res = client.post("/api/trigger/open_gemini")
    assert res.status_code == 200
    mock_exec.assert_called_once()


def test_volume_endpoint():
    res = client.post("/api/volume/42")
    assert res.status_code == 200
    assert res.json()["audio"]["volume"] == 42


def test_mic_and_output_endpoints():
    mic_res = client.post("/api/audio/mic-mute")
    assert mic_res.status_code == 200
    out_res = client.post("/api/audio/switch-output")
    assert out_res.status_code == 200


@patch("server.process_clipboard_text", return_value="Polished English text")
def test_ai_pipeline_updates_clipboard(mock_ai):
    res = client.post("/api/ai/polish")
    assert res.status_code == 200
    assert res.json()["clipboard"] == "Polished English text"
    mock_ai.assert_called_once()