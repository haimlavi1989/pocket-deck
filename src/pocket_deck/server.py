import asyncio
import atexit
import json
import logging
import os
import socket
from collections.abc import AsyncIterator
from contextlib import ExitStack, asynccontextmanager, suppress
from importlib.resources import as_file, files
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from pocket_deck import __version__
from pocket_deck.audio_manager import AudioController
from pocket_deck.context_monitor import SystemContextMonitor
from pocket_deck.language_manager import LanguageController
from pocket_deck.media_manager import MediaController
from pocket_deck.models import DeckConfig, ExecutionResult
from pocket_deck.paths import resolve_config_path
from pocket_deck.registry import CommandRegistry
from pocket_deck.security import (
    WILDCARD_HOSTS,
    authenticate_websocket,
    detect_listen_host,
    detect_listen_port,
    get_or_create_token,
    print_pairing_banner,
    require_auth,
    require_csrf_and_auth,
    resolve_pairing_host,
)

logging.basicConfig(
    level=os.getenv("POCKET_DECK_LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
)
logger = logging.getLogger("pocket_deck.server")
APP_VERSION: str = __version__


_resource_stack = ExitStack()
atexit.register(_resource_stack.close)
CONFIG_PATH = resolve_config_path()
STATIC_DIR: Path = _resource_stack.enter_context(as_file(files("pocket_deck").joinpath("static")))
WS_SEND_TIMEOUT_SEC = 1.0

audio = AudioController()
media = MediaController()
monitor = SystemContextMonitor()
language = LanguageController()
commands = CommandRegistry(language_ctrl=language)
clients: set[WebSocket] = set()
_config_cache: tuple[Path, int, int, DeckConfig] | None = None
_default_config_cache: DeckConfig | None = None

state: dict[str, Any] = {
    "version": APP_VERSION,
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


def load_config(*, fallback_to_cache: bool = False) -> DeckConfig:
    global _config_cache, _default_config_cache
    if not CONFIG_PATH.exists():
        if _default_config_cache is None:
            raw_default = (
                files("pocket_deck").joinpath("default_config.json").read_text(encoding="utf-8")
            )
            _default_config_cache = DeckConfig.model_validate(json.loads(raw_default))
        return _default_config_cache
    try:
        stat = CONFIG_PATH.stat()
        if (
            _config_cache is not None
            and _config_cache[0] == CONFIG_PATH
            and _config_cache[1] == stat.st_mtime_ns
            and _config_cache[2] == stat.st_size
        ):
            return _config_cache[3]
        raw = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        cfg = DeckConfig.model_validate(raw)
        _config_cache = (CONFIG_PATH, stat.st_mtime_ns, stat.st_size, cfg)
        return cfg
    except Exception:
        if fallback_to_cache and _config_cache is not None and _config_cache[0] == CONFIG_PATH:
            logger.warning("Invalid config.json during reload; keeping last valid config")
            return _config_cache[3]
        raise


def get_local_ip() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            return str(s.getsockname()[0])
    except OSError:
        logger.debug("Could not determine LAN IP; falling back to loopback", exc_info=True)
        return "127.0.0.1"


async def _send_client(ws: WebSocket, payload: str) -> WebSocket | None:
    try:
        await asyncio.wait_for(ws.send_text(payload), timeout=WS_SEND_TIMEOUT_SEC)
        return None
    except Exception:
        logger.debug("Dropping slow or closed WebSocket client", exc_info=True)
        return ws


async def broadcast_state() -> None:
    if not clients:
        return
    payload = json.dumps({"type": "state", "data": state})
    results = await asyncio.gather(
        *(_send_client(ws, payload) for ws in list(clients)),
        return_exceptions=True,
    )
    for result in results:
        if isinstance(result, WebSocket):
            clients.discard(result)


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


def _apply_foreground_context(config: DeckConfig, fg: dict[str, str]) -> tuple[bool, str | None]:
    """Update state['context'] atomically on the event loop without overwriting manual pins."""
    ctx: dict[str, str] = state["context"]
    prev_profile = str(ctx.get("active_profile", "default"))
    changed = False

    if ctx.get("process") != fg["process"] or ctx.get("title") != fg["title"]:
        ctx["process"] = fg["process"]
        ctx["title"] = fg["title"]
        changed = True

    pref_lang: str | None = None
    if ctx.get("mode", "auto") == "auto":
        resolved = config.resolve_profile_id(fg["process"], fg["title"])
        if resolved != prev_profile:
            ctx["active_profile"] = resolved
            changed = True
            if resolved in config.profiles:
                pref_lang = config.profiles[resolved].preferred_language

    return changed, pref_lang


async def _poll_system_once() -> None:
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

    config = load_config(fallback_to_cache=True)
    fg = await asyncio.to_thread(monitor.get_foreground_app)
    ctx_changed, pref_lang = _apply_foreground_context(config, fg)
    if ctx_changed:
        changed = True
        if pref_lang:
            state["language"] = await asyncio.to_thread(language.set_language, pref_lang)

    new_lang = await asyncio.to_thread(language.get_state)
    if new_lang != state["language"]:
        state["language"] = new_lang
        changed = True

    if changed:
        await broadcast_state()


async def system_monitor_loop() -> None:
    while True:
        await asyncio.sleep(0.6)
        try:
            await _poll_system_once()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Unhandled error during system monitor tick")


def _warn_if_legacy_cwd_config_ignored() -> None:
    legacy_path = Path("config.json")
    if not legacy_path.is_file():
        return
    try:
        resolved_legacy = legacy_path.resolve()
        if resolved_legacy == CONFIG_PATH.resolve():
            return
    except OSError:
        return
    logger.warning(
        "Found legacy %s in CWD, but active config path is %s. "
        "Pass --config %s or move the file to %s to use it.",
        resolved_legacy,
        CONFIG_PATH,
        resolved_legacy,
        CONFIG_PATH,
    )


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    try:
        get_or_create_token()
    except ValueError as exc:
        logger.error("Startup aborted due to invalid token configuration: %s", exc)
        raise
    _warn_if_legacy_cwd_config_ignored()
    config = load_config()
    state["audio"] = await asyncio.to_thread(audio.get_state)
    state["media"] = await media.get_state()
    state["language"] = await asyncio.to_thread(language.get_state)
    state["telemetry"] = await asyncio.to_thread(monitor.get_telemetry)
    fg = await asyncio.to_thread(monitor.get_foreground_app)
    _apply_foreground_context(config, fg)

    bind_host = detect_listen_host()
    lan_ip = get_local_ip() if bind_host in WILDCARD_HOSTS else ""
    display_host = resolve_pairing_host(bind_host, lan_ip)
    port = detect_listen_port()
    print_pairing_banner(display_host, port=port, version=APP_VERSION)
    task = asyncio.create_task(system_monitor_loop())
    try:
        yield
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task


app = FastAPI(title="Pocket Deck", version=APP_VERSION, lifespan=lifespan)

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
    config = load_config(fallback_to_cache=True)
    state["audio"] = await asyncio.to_thread(audio.get_state)
    state["media"] = await media.get_state()
    state["language"] = await asyncio.to_thread(language.get_state)
    state["telemetry"] = await asyncio.to_thread(monitor.get_telemetry)
    fg = await asyncio.to_thread(monitor.get_foreground_app)
    _apply_foreground_context(config, fg)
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
    config = load_config(fallback_to_cache=True)
    try:
        result = await commands.execute(button_id, config)
        if result.language is not None:
            state["language"] = result.language
            await broadcast_state()
        return result
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("Failed executing button '%s'", button_id)
        raise HTTPException(status_code=500, detail="Internal action execution error") from exc


@app.post("/api/language/cycle", dependencies=[Depends(require_csrf_and_auth)])
async def cycle_keyboard_language() -> dict[str, Any]:
    state["language"] = await asyncio.to_thread(language.cycle_language)
    await broadcast_state()
    return {"status": "ok", "language": state["language"]}


@app.post("/api/context/profile/{profile_id}", dependencies=[Depends(require_csrf_and_auth)])
async def set_profile_mode(profile_id: str) -> dict[str, Any]:
    config = load_config(fallback_to_cache=True)
    if profile_id == "auto":
        state["context"]["mode"] = "auto"
        fg = await asyncio.to_thread(monitor.get_foreground_app)
        _apply_foreground_context(config, fg)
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
