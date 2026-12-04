from unittest.mock import patch

from fastapi.testclient import TestClient

from server import app

client = TestClient(app)


def test_get_config():
    res = client.get("/api/config")
    assert res.status_code == 200
    assert len(res.json()["buttons"]) == 12


def test_unknown_button_404():
    assert client.post("/api/trigger/unknown").status_code == 404


@patch("server.execute_action")
def test_valid_button(mock_exec):
    res = client.post("/api/trigger/open_gemini")
    assert res.status_code == 200
    mock_exec.assert_called_once()
