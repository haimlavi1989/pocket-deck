import json
import socket
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from actions import execute_action, set_volume

BASE_DIR = Path(__file__).parent
CONFIG_PATH = BASE_DIR / "config.json"
STATIC_DIR = BASE_DIR / "static"


def load_config() -> dict:
    return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))


def build_registry(config: dict) -> dict[str, dict]:
    items = config.get("buttons", []) + config.get("audio_bar", [])
    return {item["id"]: item for item in items}


def get_local_ip() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"


@asynccontextmanager
async def lifespan(_: FastAPI):
    print(f"\nPocket Deck running! Open on your phone: http://{get_local_ip()}:8000\n")
    yield


app = FastAPI(title="Pocket Deck", lifespan=lifespan)

if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.get("/")
def serve_ui():
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/config")
def get_config():
    return load_config()


@app.post("/api/trigger/{button_id}")
def trigger_button(button_id: str):
    config = load_config()
    registry = build_registry(config)
    btn = registry.get(button_id)
    if not btn:
        raise HTTPException(status_code=404, detail=f"Unknown button_id: {button_id}")
    try:
        execute_action(btn["type"], btn["payload"], registry)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return {"status": "ok", "triggered": button_id}


@app.post("/api/volume/{level}")
def update_volume(level: int):
    if not 0 <= level <= 100:
        raise HTTPException(status_code=400, detail="Volume must be between 0 and 100")
    try:
        set_volume(level)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return {"status": "ok", "volume": level}