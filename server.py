import asyncio
import json
import socket
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from audio_manager import AudioController
from context_monitor import SystemContextMonitor
from language_manager import LanguageController
from media_manager import MediaController
from models import DeckConfig, ExecutionResult
from registry import CommandRegistry
from security import (
    authenticate_websocket,
    print_pairing_banner,
    require_auth,
    require_csrf_and_auth,
)

BASE_DIR = Path(__file__).parent
CONFIG_PATH = BASE_DIR / "config.json"
STATIC_DIR = BASE_DIR / "static"

audio = AudioController()
media = MediaController()
monitor = SystemContextMonitor()
language = LanguageController()
commands = CommandRegistry(language_ctrl=language)
clients: set[WebSocket] = set()
state: dict[str, Any] = {
    "audio": {},
    "media": {},
    "language": {"current": "EN", "layouts": ["EN"]},
    "telemetry": {"cpu_percent": 0, "ram_percent": 0},
    "context": {
        "process": "",
        "title": "",
        "active_profile": "default",
        "mode": "auto",
    },
}


def load_config() -> DeckConfig:
    raw = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    return DeckConfig.model_validate(raw)


def get_local_ip() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            return str(s.getsockname()[0])
    except OSError:
        return "127.0.0.1"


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


# --- Built-in Hardware, Media & Language Commands ---


@commands.register("vol_mute")
async def _cmd_vol_mute() -> ExecutionResult:
    state["audio"] = await asyncio.to_thread(audio.toggle_mute)
    await broadcast_state()
    return ExecutionResult(triggered="vol_mute", audio=state["audio"])


@commands.register("vol_down")
async def _cmd_vol_down() -> ExecutionResult:
    state["audio"] = await asyncio.to_thread(audio.step_volume, -5)
    await broadcast_state()
    return ExecutionResult(triggered="vol_down", audio=state["audio"])


@commands.register("vol_up")
async def _cmd_vol_up() -> ExecutionResult:
    state["audio"] = await asyncio.to_thread(audio.step_volume, 5)
    await broadcast_state()
    return ExecutionResult(triggered="vol_up", audio=state["audio"])


@commands.register("media_play")
async def _cmd_media_play() -> ExecutionResult:
    state["media"] = await media.toggle_play_pause()
    await broadcast_state()
    return ExecutionResult(triggered="media_play", media=state["media"])


@commands.register("media_next")
async def _cmd_media_next() -> ExecutionResult:
    state["media"] = await media.next_track()
    await broadcast_state()
    return ExecutionResult(triggered="media_next", media=state["media"])


@commands.register("media_prev")
async def _cmd_media_prev() -> ExecutionResult:
    state["media"] = await media.prev_track()
    await broadcast_state()
    return ExecutionResult(triggered="media_prev", media=state["media"])


@commands.register("lang_cycle")
async def _cmd_lang_cycle() -> ExecutionResult:
    state["language"] = await asyncio.to_thread(language.cycle_language)
    await broadcast_state()
    return ExecutionResult(triggered="lang_cycle", language=state["language"])


def _sync_context_snapshot(config: DeckConfig) -> dict[str, str]:
    fg = monitor.get_foreground_app()
    current_ctx: dict[str, str] = dict(state["context"])
    current_ctx["process"] = fg["process"]
    current_ctx["title"] = fg["title"]

    if current_ctx.get("mode", "auto") == "auto":
        current_ctx["active_profile"] = config.resolve_profile_id(fg["process"], fg["title"])
    return current_ctx


async def system_monitor_loop() -> None:
    while True:
        await asyncio.sleep(0.6)
        changed = False

        new_audio = await asyncio.to_thread(audio.get_state)
        if new_audio != state["audio"]:
            state["audio"] = new_audio
            changed = True

        new_media = await media.get_state()
        if new_media != state["media"]:
            state["media"] = new_media
            changed = True

        new_telemetry = await asyncio.to_thread(monitor.get_telemetry)
        if new_telemetry != state["telemetry"]:
            state["telemetry"] = new_telemetry
            changed = True

        config = load_config()
        prev_profile = str(state["context"].get("active_profile", "default"))
        new_context = await asyncio.to_thread(_sync_context_snapshot, config)
        if new_context != state["context"]:
            state["context"] = new_context
            changed = True

            next_profile = new_context.get("active_profile", "default")
            if next_profile != prev_profile and next_profile in config.profiles:
                pref_lang = config.profiles[next_profile].preferred_language
                if pref_lang:
                    state["language"] = await asyncio.to_thread(language.set_language, pref_lang)

        new_lang = await asyncio.to_thread(language.get_state)
        if new_lang != state["language"]:
            state["language"] = new_lang
            changed = True

        if changed:
            await broadcast_state()


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    config = load_config()
    state["audio"] = await asyncio.to_thread(audio.get_state)
    state["media"] = await media.get_state()
    state["language"] = await asyncio.to_thread(language.get_state)
    state["telemetry"] = await asyncio.to_thread(monitor.get_telemetry)
    state["context"] = await asyncio.to_thread(_sync_context_snapshot, config)
    print_pairing_banner(get_local_ip(), port=8000)
    task = asyncio.create_task(system_monitor_loop())
    try:
        yield
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task


app = FastAPI(title="Pocket Deck", version="3.2.0", lifespan=lifespan)

if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.get("/")
def serve_ui() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/config", dependencies=[Depends(require_auth)])
def get_config() -> DeckConfig:
    return load_config()


@app.get("/api/state", dependencies=[Depends(require_auth)])
async def get_state() -> dict[str, Any]:
    config = load_config()
    state["audio"] = await asyncio.to_thread(audio.get_state)
    state["media"] = await media.get_state()
    state["language"] = await asyncio.to_thread(language.get_state)
    state["telemetry"] = await asyncio.to_thread(monitor.get_telemetry)
    state["context"] = await asyncio.to_thread(_sync_context_snapshot, config)
    return state


@app.websocket("/ws")
async def websocket_endpoint(ws: WebSocket) -> None:
    if not await authenticate_websocket(ws):
        return
    await ws.accept()
    clients.add(ws)
    try:
        await ws.send_text(json.dumps({"type": "state", "data": state}))
        while True:
            await ws.receive_text()
    except WebSocketDisconnect:
        clients.discard(ws)


@app.post(
    "/api/trigger/{button_id}",
    response_model=ExecutionResult,
    dependencies=[Depends(require_csrf_and_auth)],
)
async def trigger_button(button_id: str) -> ExecutionResult:
    config = load_config()
    try:
        result = await commands.execute(button_id, config)
        if result.language is not None:
            state["language"] = result.language
            await broadcast_state()
        return result
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.post("/api/language/cycle", dependencies=[Depends(require_csrf_and_auth)])
async def cycle_keyboard_language() -> dict[str, Any]:
    state["language"] = await asyncio.to_thread(language.cycle_language)
    await broadcast_state()
    return {"status": "ok", "language": state["language"]}


@app.post("/api/context/profile/{profile_id}", dependencies=[Depends(require_csrf_and_auth)])
async def set_profile_mode(profile_id: str) -> dict[str, Any]:
    config = load_config()
    if profile_id == "auto":
        state["context"]["mode"] = "auto"
        state["context"] = await asyncio.to_thread(_sync_context_snapshot, config)
    elif profile_id == "default" or profile_id in config.profiles:
        state["context"]["mode"] = "manual"
        state["context"]["active_profile"] = profile_id
    else:
        raise HTTPException(status_code=404, detail=f"Unknown profile: {profile_id}")

    await broadcast_state()
    return {"status": "ok", "context": state["context"]}


@app.post("/api/volume/{level}", dependencies=[Depends(require_csrf_and_auth)])
async def update_volume(level: int) -> dict[str, Any]:
    if not 0 <= level <= 100:
        raise HTTPException(status_code=400, detail="Volume must be between 0 and 100")
    state["audio"] = await asyncio.to_thread(audio.set_volume, level)
    await broadcast_state()
    return {"status": "ok", "audio": state["audio"]}


@app.post("/api/audio/mic-mute", dependencies=[Depends(require_csrf_and_auth)])
async def toggle_mic() -> dict[str, Any]:
    state["audio"] = await asyncio.to_thread(audio.toggle_mic_mute)
    await broadcast_state()
    return {"status": "ok", "audio": state["audio"]}


@app.post("/api/audio/switch-output", dependencies=[Depends(require_csrf_and_auth)])
async def switch_output() -> dict[str, Any]:
    state["audio"] = await asyncio.to_thread(audio.cycle_output_device)
    await broadcast_state()
    return {"status": "ok", "audio": state["audio"]}