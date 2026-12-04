import asyncio
import json
import socket
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import Any

import pyperclip
from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from actions import execute_action
from ai_utils import process_clipboard_text
from audio_manager import AudioController

BASE_DIR = Path(__file__).parent
CONFIG_PATH = BASE_DIR / "config.json"
STATIC_DIR = BASE_DIR / "static"

audio = AudioController()
clients: set[WebSocket] = set()
state: dict[str, Any] = {
    "clipboard": "",
    "ai_status": "idle",  # idle | processing | ready | error
    "ai_message": "",
    "audio": {},
}


def load_config() -> dict[str, Any]:
    return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))


def build_registry(config: dict[str, Any]) -> dict[str, dict[str, Any]]:
    items = config.get("buttons", []) + config.get("audio_bar", [])
    return {item["id"]: item for item in items}


def get_local_ip() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"


def safe_read_clipboard() -> str:
    try:
        val = pyperclip.paste()
        return val if isinstance(val, str) else ""
    except Exception:
        return state["clipboard"]


def safe_write_clipboard(text: str) -> None:
    with suppress(Exception):
        pyperclip.copy(text)


async def broadcast_state() -> None:
    if not clients:
        return
    payload = json.dumps({"type": "state", "data": state})
    stale: list[WebSocket] = []
    for ws in list(clients):
        try:
            await ws.send_text(payload)
        except Exception:
            stale.append(ws)
    for ws in stale:
        clients.discard(ws)


async def system_monitor_loop() -> None:
    while True:
        await asyncio.sleep(0.6)
        changed = False

        clip = await asyncio.to_thread(safe_read_clipboard)
        if clip != state["clipboard"]:
            state["clipboard"] = clip
            if state["ai_status"] != "processing":
                state["ai_status"] = "idle"
                state["ai_message"] = ""
            changed = True

        new_audio = await asyncio.to_thread(audio.get_state)
        if new_audio != state["audio"]:
            state["audio"] = new_audio
            changed = True

        if changed:
            await broadcast_state()


@asynccontextmanager
async def lifespan(_: FastAPI):
    state["clipboard"] = await asyncio.to_thread(safe_read_clipboard)
    state["audio"] = await asyncio.to_thread(audio.get_state)
    print(f"\nPocket Deck v2.0 running! Open on your phone: http://{get_local_ip()}:8000\n")
    task = asyncio.create_task(system_monitor_loop())
    try:
        yield
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task


app = FastAPI(title="Pocket Deck", version="2.0.0", lifespan=lifespan)

if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.get("/")
def serve_ui():
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/config")
def get_config():
    return load_config()


@app.get("/api/state")
def get_state():
    state["audio"] = audio.get_state()
    return state


@app.websocket("/ws")
async def websocket_endpoint(ws: WebSocket):
    await ws.accept()
    clients.add(ws)
    try:
        await ws.send_text(json.dumps({"type": "state", "data": state}))
        while True:
            await ws.receive_text()
    except WebSocketDisconnect:
        clients.discard(ws)


@app.post("/api/trigger/{button_id}")
async def trigger_button(button_id: str):
    if button_id == "vol_mute":
        state["audio"] = await asyncio.to_thread(audio.toggle_mute)
        await broadcast_state()
        return {"status": "ok", "triggered": button_id, "audio": state["audio"]}
    if button_id == "vol_down":
        state["audio"] = await asyncio.to_thread(audio.step_volume, -6)
        await broadcast_state()
        return {"status": "ok", "triggered": button_id, "audio": state["audio"]}
    if button_id == "vol_up":
        state["audio"] = await asyncio.to_thread(audio.step_volume, 6)
        await broadcast_state()
        return {"status": "ok", "triggered": button_id, "audio": state["audio"]}

    config = load_config()
    registry = build_registry(config)
    btn = registry.get(button_id)
    if not btn:
        raise HTTPException(status_code=404, detail=f"Unknown button_id: {button_id}")
    try:
        await asyncio.to_thread(execute_action, btn["type"], btn["payload"], registry)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return {"status": "ok", "triggered": button_id}


@app.post("/api/volume/{level}")
async def update_volume(level: int):
    if not 0 <= level <= 100:
        raise HTTPException(status_code=400, detail="Volume must be between 0 and 100")
    state["audio"] = await asyncio.to_thread(audio.set_volume, level)
    await broadcast_state()
    return {"status": "ok", "audio": state["audio"]}


@app.post("/api/audio/mic-mute")
async def toggle_mic():
    state["audio"] = await asyncio.to_thread(audio.toggle_mic_mute)
    await broadcast_state()
    return {"status": "ok", "audio": state["audio"]}


@app.post("/api/audio/switch-output")
async def switch_output():
    state["audio"] = await asyncio.to_thread(audio.cycle_output_device)
    await broadcast_state()
    return {"status": "ok", "audio": state["audio"]}


@app.post("/api/ai/{mode}")
async def run_ai_pipeline(mode: str):
    source_text = state["clipboard"] or await asyncio.to_thread(safe_read_clipboard)
    state["ai_status"] = "processing"
    state["ai_message"] = f"Running {mode}..."
    await broadcast_state()

    try:
        result = await asyncio.to_thread(process_clipboard_text, mode, source_text)
        await asyncio.to_thread(safe_write_clipboard, result)
        state["clipboard"] = result
        state["ai_status"] = "ready"
        state["ai_message"] = "Copied to Clipboard (Ctrl+V)"
    except Exception as exc:
        state["ai_status"] = "error"
        state["ai_message"] = str(exc)
        await broadcast_state()
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    await broadcast_state()
    return {"status": "ok", "mode": mode, "clipboard": result}