"""Smoke test a non-editable wheel installation outside the repository root."""

import os
from pathlib import Path

from fastapi.testclient import TestClient

import pocket_deck
from pocket_deck.server import app


def main() -> None:
    assert pocket_deck.__file__ is not None
    assert Path(pocket_deck.__file__).resolve().parent.parent.name != "src"

    token = os.environ["POCKET_DECK_TOKEN"]
    headers = {"Authorization": f"Bearer {token}"}
    with TestClient(app) as client:
        assert client.get("/").status_code == 200
        assert client.get("/static/vendor/lucide.min.js").status_code == 200
        cfg_resp = client.get("/api/config", headers=headers)
        assert cfg_resp.status_code == 200
        assert len(cfg_resp.json()["buttons"]) > 0
    print("Non-editable wheel smoke test passed")


if __name__ == "__main__":
    main()
