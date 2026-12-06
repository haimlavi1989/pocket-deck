import asyncio
import json
import logging
import socket
import weakref
from collections.abc import AsyncIterator
from contextlib import ExitStack, asynccontextmanager, suppress
from dataclasses import dataclass, field
from importlib.resources import as_file, files
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import Depends, FastAPI, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi import Path as PathParam
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from pocket_deck import __version__
from pocket_deck.backends import (
    PlatformBackends,
    UnsupportedPlatformError,
    build_default_backends,
)
from pocket_deck.models import DeckConfig
from pocket_deck.paths import resolve_config_path
from pocket_deck.registry import CommandRegistry, UnknownButtonError
from pocket_deck.security import WILDCARD_HOSTS, TokenManager, resolve_pairing_host
from pocket_deck.state import (
    AudioResponse,
    ContextResponse,
    ExecutionResult,
    ForegroundApp,
    LanguageResponse,
    StateEnvelope,
    SystemState,
)

logger = logging.getLogger("pocket_deck.server")
APP_VERSION: str = __version__


def get_local_ip() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            return str(s.getsockname()[0])
    except OSError:
        logger.debug("Could not determine LAN IP; falling back to loopback", exc_info=True)
        return "127.0.0.1"


@dataclass(frozen=True)
class AppSettings:
    """Immutable runtime configuration for a Pocket Deck application instance."""

    config_path: Path | None = None
    token_file: Path | None = None
    bind_host: str = "0.0.0.0"
    port: int = 8000
    ws_send_timeout_sec: float = 1.0
    poll_interval_sec: float = 0.6
    enable_monitor_loop: bool = True
    print_banner: bool = True
    expose_docs: bool = False


@dataclass
class AppRuntime:
    """Encapsulates per-application typed state, caches, backends, and WebSocket clients."""

    settings: AppSettings
    config_path: Path
    token_manager: TokenManager
    backends: PlatformBackends
    commands: CommandRegistry
    clients: set[WebSocket] = field(default_factory=set)
    state: SystemState = field(default_factory=lambda: SystemState(version=APP_VERSION))
    _config_cache: tuple[Path, int, int, DeckConfig] | None = field(default=None, repr=False)
    _default_config_cache: DeckConfig | None = field(default=None, repr=False)

    def load_config(self, *, fallback_to_cache: bool = False) -> DeckConfig:
        if not self.config_path.exists():
            if self._default_config_cache is None:
                raw_default = (
                    files("pocket_deck").joinpath("default_config.json").read_text(encoding="utf-8")
                )
                self._default_config_cache = DeckConfig.model_validate(json.loads(raw_default))
            return self._default_config_cache
        try:
            stat = self.config_path.stat()
            if (
                self._config_cache is not None
                and self._config_cache[0] == self.config_path
                and self._config_cache[1] == stat.st_mtime_ns
                and self._config_cache[2] == stat.st_size
            ):
                return self._config_cache[3]
            raw = json.loads(self.config_path.read_text(encoding="utf-8"))
            cfg = DeckConfig.model_validate(raw)
            self._config_cache = (self.config_path, stat.st_mtime_ns, stat.st_size, cfg)
            return cfg
        except Exception:
            if (
                fallback_to_cache
                and self._config_cache is not None
                and self._config_cache[0] == self.config_path
            ):
                logger.warning("Invalid config.json during reload; keeping last valid config")
                return self._config_cache[3]
            raise

    def warn_if_legacy_cwd_config_ignored(self) -> None:
        legacy_path = Path("config.json")
        if not legacy_path.is_file():
            return
        try:
            resolved_legacy = legacy_path.resolve()
            if resolved_legacy == self.config_path.resolve():
                return
        except OSError:
            return
        logger.warning(
            "Found legacy %s in CWD, but active config path is %s. "
            "Pass --config %s or move the file to %s to use it.",
            resolved_legacy,
            self.config_path,
            resolved_legacy,
            self.config_path,
        )

    def serialize_state_envelope(self) -> str:
        return StateEnvelope(data=self.state).model_dump_json()

    async def _send_client(self, ws: WebSocket, payload: str) -> WebSocket | None:
        try:
            await asyncio.wait_for(ws.send_text(payload), timeout=self.settings.ws_send_timeout_sec)
            return None
        except Exception:
            logger.debug("Dropping slow or closed WebSocket client", exc_info=True)
            return ws

    async def broadcast_state(self) -> None:
        if not self.clients:
            return
        payload = self.serialize_state_envelope()
        results = await asyncio.gather(
            *(self._send_client(ws, payload) for ws in list(self.clients)),
            return_exceptions=True,
        )
        for result in results:
            if isinstance(result, WebSocket):
                self.clients.discard(result)

    def apply_foreground_context(
        self, config: DeckConfig, fg: ForegroundApp
    ) -> tuple[bool, str | None]:
        """Update context state atomically without overwriting manual pins."""
        ctx = self.state.context
        prev_profile = ctx.active_profile
        changed = False

        supported = bool(self.backends.monitor.supports_foreground)
        if ctx.supported != supported:
            ctx.supported = supported
            changed = True

        if ctx.process != fg.process or ctx.title != fg.title:
            ctx.process = fg.process
            ctx.title = fg.title
            changed = True

        pref_lang: str | None = None
        if ctx.mode == "auto":
            resolved = config.resolve_profile_id(fg.process, fg.title)
            if resolved != prev_profile:
                ctx.active_profile = resolved
                changed = True
                if resolved in config.profiles:
                    pref_lang = config.profiles[resolved].preferred_language

        return changed, pref_lang

    async def refresh_state(self, config: DeckConfig) -> SystemState:
        self.state.audio = await asyncio.to_thread(self.backends.audio.get_state)
        self.state.media = await self.backends.media.get_state()
        self.state.language = await asyncio.to_thread(self.backends.language.get_state)
        self.state.telemetry = await asyncio.to_thread(self.backends.monitor.get_telemetry)
        fg = await asyncio.to_thread(self.backends.monitor.get_foreground_app)
        self.apply_foreground_context(config, fg)
        return self.state

    async def poll_system_once(self) -> None:
        changed = False

        new_audio = await asyncio.to_thread(self.backends.audio.get_state)
        if new_audio != self.state.audio:
            self.state.audio = new_audio
            changed = True

        new_media = await self.backends.media.get_state()
        if new_media != self.state.media:
            self.state.media = new_media
            changed = True

        new_telemetry = await asyncio.to_thread(self.backends.monitor.get_telemetry)
        if new_telemetry != self.state.telemetry:
            self.state.telemetry = new_telemetry
            changed = True

        config = self.load_config(fallback_to_cache=True)
        fg = await asyncio.to_thread(self.backends.monitor.get_foreground_app)
        ctx_changed, pref_lang = self.apply_foreground_context(config, fg)
        if ctx_changed:
            changed = True
            if pref_lang:
                with suppress(UnsupportedPlatformError):
                    self.state.language = await asyncio.to_thread(
                        self.backends.language.set_language, pref_lang
                    )

        new_lang = await asyncio.to_thread(self.backends.language.get_state)
        if new_lang != self.state.language:
            self.state.language = new_lang
            changed = True

        if changed:
            await self.broadcast_state()

    async def system_monitor_loop(self) -> None:
        while True:
            await asyncio.sleep(self.settings.poll_interval_sec)
            try:
                await self.poll_system_once()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Unhandled error during system monitor tick")


def _register_builtin_commands(runtime: AppRuntime) -> None:
    @runtime.commands.register("vol_mute")
    async def _cmd_vol_mute() -> ExecutionResult:
        runtime.state.audio = await asyncio.to_thread(runtime.backends.audio.toggle_mute)
        await runtime.broadcast_state()
        return ExecutionResult(triggered="vol_mute", audio=runtime.state.audio)

    @runtime.commands.register("vol_down")
    async def _cmd_vol_down() -> ExecutionResult:
        runtime.state.audio = await asyncio.to_thread(runtime.backends.audio.step_volume, -5)
        await runtime.broadcast_state()
        return ExecutionResult(triggered="vol_down", audio=runtime.state.audio)

    @runtime.commands.register("vol_up")
    async def _cmd_vol_up() -> ExecutionResult:
        runtime.state.audio = await asyncio.to_thread(runtime.backends.audio.step_volume, 5)
        await runtime.broadcast_state()
        return ExecutionResult(triggered="vol_up", audio=runtime.state.audio)

    @runtime.commands.register("media_play")
    async def _cmd_media_play() -> ExecutionResult:
        runtime.state.media = await runtime.backends.media.toggle_play_pause()
        await runtime.broadcast_state()
        return ExecutionResult(triggered="media_play", media=runtime.state.media)

    @runtime.commands.register("media_next")
    async def _cmd_media_next() -> ExecutionResult:
        runtime.state.media = await runtime.backends.media.next_track()
        await runtime.broadcast_state()
        return ExecutionResult(triggered="media_next", media=runtime.state.media)

    @runtime.commands.register("media_prev")
    async def _cmd_media_prev() -> ExecutionResult:
        runtime.state.media = await runtime.backends.media.prev_track()
        await runtime.broadcast_state()
        return ExecutionResult(triggered="media_prev", media=runtime.state.media)

    @runtime.commands.register("lang_cycle")
    async def _cmd_lang_cycle() -> ExecutionResult:
        runtime.state.language = await asyncio.to_thread(runtime.backends.language.cycle_language)
        await runtime.broadcast_state()
        return ExecutionResult(triggered="lang_cycle", language=runtime.state.language)


def create_app(
    *,
    settings: AppSettings | None = None,
    backends: PlatformBackends | None = None,
) -> FastAPI:
    """Build an isolated Pocket Deck FastAPI application with injected dependencies."""
    resolved_settings = settings if settings is not None else AppSettings()
    resolved_backends = backends if backends is not None else build_default_backends()
    token_manager = TokenManager(token_file=resolved_settings.token_file)
    resolved_config_path = (
        resolved_settings.config_path
        if resolved_settings.config_path is not None
        else resolve_config_path()
    )

    runtime = AppRuntime(
        settings=resolved_settings,
        config_path=resolved_config_path,
        token_manager=token_manager,
        backends=resolved_backends,
        commands=CommandRegistry(language_ctrl=resolved_backends.language),
    )
    _register_builtin_commands(runtime)

    static_stack = ExitStack()
    static_dir: Path = static_stack.enter_context(as_file(files("pocket_deck").joinpath("static")))

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        try:
            try:
                runtime.token_manager.get_or_create_token()
            except ValueError as exc:
                logger.error("Startup aborted due to invalid token configuration: %s", exc)
                raise
            runtime.warn_if_legacy_cwd_config_ignored()
            config = runtime.load_config()
            await runtime.refresh_state(config)

            if runtime.settings.print_banner:
                lan_ip = get_local_ip() if runtime.settings.bind_host in WILDCARD_HOSTS else ""
                display_host = resolve_pairing_host(runtime.settings.bind_host, lan_ip)
                runtime.token_manager.print_pairing_banner(
                    display_host, port=runtime.settings.port, version=APP_VERSION
                )

            task: asyncio.Task[None] | None = None
            if runtime.settings.enable_monitor_loop:
                task = asyncio.create_task(runtime.system_monitor_loop())
            try:
                yield
            finally:
                if task is not None:
                    task.cancel()
                    with suppress(asyncio.CancelledError):
                        await task
        finally:
            static_stack.close()

    app = FastAPI(
        title="Pocket Deck",
        version=APP_VERSION,
        lifespan=lifespan,
        docs_url="/docs" if resolved_settings.expose_docs else None,
        redoc_url="/redoc" if resolved_settings.expose_docs else None,
        openapi_url="/openapi.json" if resolved_settings.expose_docs else None,
    )
    app.state.runtime = runtime
    weakref.finalize(app, static_stack.close)

    @app.exception_handler(UnsupportedPlatformError)
    async def _unsupported_platform_handler(_: Request, exc: Exception) -> JSONResponse:
        return JSONResponse(status_code=501, content={"detail": str(exc)})

    strict_csp = (
        "default-src 'self'; "
        "script-src 'self'; "
        "style-src 'self'; "
        "img-src 'self' data:; "
        "connect-src 'self'; "
        "frame-ancestors 'none'; "
        "base-uri 'self'; "
        "form-action 'self'"
    )

    @app.middleware("http")
    async def add_security_headers(request: Request, call_next: Any) -> Any:
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault(
            "Permissions-Policy", "camera=(), microphone=(), geolocation=()"
        )
        if request.url.path.startswith("/api/"):
            response.headers.setdefault("Cache-Control", "no-store")
        if request.url.path not in {"/docs", "/redoc"}:
            response.headers.setdefault("Content-Security-Policy", strict_csp)
        return response

    if static_dir.exists():
        app.mount("/static", StaticFiles(directory=static_dir), name="static")

    auth_dep = Depends(runtime.token_manager.require_auth)
    csrf_auth_dep = Depends(runtime.token_manager.require_csrf_and_auth)

    @app.get("/")
    def serve_ui() -> FileResponse:
        return FileResponse(static_dir / "index.html")

    @app.get("/api/config", response_model=DeckConfig, dependencies=[auth_dep])
    def get_config() -> DeckConfig:
        return runtime.load_config()

    @app.get("/api/state", response_model=SystemState, dependencies=[auth_dep])
    async def get_state() -> SystemState:
        config = runtime.load_config(fallback_to_cache=True)
        return await runtime.refresh_state(config)

    @app.websocket("/ws")
    async def websocket_endpoint(ws: WebSocket) -> None:
        if not await runtime.token_manager.authenticate_websocket(ws):
            return
        subprotocol = runtime.token_manager.negotiate_ws_subprotocol(ws)
        await ws.accept(subprotocol=subprotocol)
        runtime.clients.add(ws)
        try:
            await ws.send_text(runtime.serialize_state_envelope())
            while True:
                await ws.receive_text()
        except WebSocketDisconnect:
            pass
        finally:
            runtime.clients.discard(ws)

    @app.post(
        "/api/trigger/{button_id}",
        response_model=ExecutionResult,
        dependencies=[csrf_auth_dep],
    )
    async def trigger_button(
        button_id: str,
        mode: Literal["tap", "hold"] = Query(default="tap"),
    ) -> ExecutionResult:
        config = runtime.load_config(fallback_to_cache=True)
        try:
            result = await runtime.commands.execute(button_id, config, mode=mode)
            if result.language is not None:
                runtime.state.language = result.language
                await runtime.broadcast_state()
            return result
        except UnknownButtonError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except UnsupportedPlatformError:
            raise
        except Exception as exc:
            logger.exception("Failed executing button '%s'", button_id)
            raise HTTPException(status_code=500, detail="Internal action execution error") from exc

    @app.post(
        "/api/language/cycle",
        response_model=LanguageResponse,
        dependencies=[csrf_auth_dep],
    )
    async def cycle_keyboard_language() -> LanguageResponse:
        runtime.state.language = await asyncio.to_thread(runtime.backends.language.cycle_language)
        await runtime.broadcast_state()
        return LanguageResponse(language=runtime.state.language)

    @app.post(
        "/api/context/profile/{profile_id}",
        response_model=ContextResponse,
        dependencies=[csrf_auth_dep],
    )
    async def set_profile_mode(profile_id: str) -> ContextResponse:
        config = runtime.load_config(fallback_to_cache=True)
        if profile_id == "auto":
            runtime.state.context.mode = "auto"
            fg = await asyncio.to_thread(runtime.backends.monitor.get_foreground_app)
            runtime.apply_foreground_context(config, fg)
        elif profile_id == "default" or profile_id in config.profiles:
            runtime.state.context.mode = "manual"
            runtime.state.context.active_profile = profile_id
        else:
            raise HTTPException(status_code=404, detail=f"Unknown profile: {profile_id}")

        await runtime.broadcast_state()
        return ContextResponse(context=runtime.state.context)

    @app.post(
        "/api/volume/{level}",
        response_model=AudioResponse,
        dependencies=[csrf_auth_dep],
    )
    async def update_volume(
        level: Annotated[int, PathParam(ge=0, le=100)],
    ) -> AudioResponse:
        runtime.state.audio = await asyncio.to_thread(runtime.backends.audio.set_volume, level)
        await runtime.broadcast_state()
        return AudioResponse(audio=runtime.state.audio)

    @app.post(
        "/api/audio/mic-mute",
        response_model=AudioResponse,
        dependencies=[csrf_auth_dep],
    )
    async def toggle_mic() -> AudioResponse:
        runtime.state.audio = await asyncio.to_thread(runtime.backends.audio.toggle_mic_mute)
        await runtime.broadcast_state()
        return AudioResponse(audio=runtime.state.audio)

    @app.post(
        "/api/audio/switch-output",
        response_model=AudioResponse,
        dependencies=[csrf_auth_dep],
    )
    async def switch_output() -> AudioResponse:
        runtime.state.audio = await asyncio.to_thread(runtime.backends.audio.cycle_output_device)
        await runtime.broadcast_state()
        return AudioResponse(audio=runtime.state.audio)

    return app
