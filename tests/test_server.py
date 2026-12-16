import asyncio
import json
import logging
import sys
from collections.abc import Iterator
from dataclasses import FrozenInstanceError
from pathlib import Path
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import FastAPI, WebSocket
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from pocket_deck.backends import (
    PlatformBackends,
    UnsupportedPlatformError,
    build_default_backends,
)
from pocket_deck.server import APP_VERSION, AppRuntime, AppSettings, create_app
from pocket_deck.state import (
    AudioState,
    ForegroundApp,
    LanguageState,
    MediaState,
    TelemetryState,
)

TEST_TOKEN = "local-unit-test-token-value"
AUTH_HEADERS = {
    "Authorization": f"Bearer {TEST_TOKEN}",
    "X-PocketDeck-Client": "1",
}

# Explicit wire-format keys consumed by static/index.html (independent of Pydantic models)
WIRE_ENVELOPE_KEYS = {"type", "data"}
WIRE_STATE_KEYS = {"version", "audio", "media", "language", "telemetry", "context"}
WIRE_AUDIO_KEYS = {
    "supported",
    "volume",
    "muted",
    "mic_muted",
    "output_device",
    "output_devices",
}
WIRE_MEDIA_KEYS = {"supported", "is_playing", "status", "title", "has_session"}
WIRE_LANGUAGE_KEYS = {"supported", "current", "layouts"}
WIRE_TELEMETRY_KEYS = {"cpu_percent", "ram_percent"}
WIRE_CONTEXT_KEYS = {"supported", "process", "title", "active_profile", "mode"}

FIXTURE_CONFIG: dict[str, Any] = {
    "grid": {"cols": 4, "rows": 3},
    "audio_bar": [
        {
            "id": "vol_mute",
            "label": "Mute",
            "icon": "volume-x",
            "type": "hotkey",
            "payload": ["volumemute"],
        }
    ],
    "buttons": [
        {
            "id": "open_docs",
            "label": "Docs",
            "sublabel": "WEB",
            "icon": "book-open",
            "color": "#38bdf8",
            "type": "url",
            "payload": "https://example.com",
        }
    ],
    "profiles": {
        "cursor": {
            "label": "CURSOR",
            "match_processes": ["cursor.exe"],
            "preferred_language": "en",
            "buttons": [
                {
                    "id": "ide_palette",
                    "label": "Palette",
                    "icon": "command",
                    "color": "#10b981",
                    "type": "hotkey",
                    "payload": ["ctrl", "shift", "p"],
                }
            ],
        }
    },
}


def _assert_wire_state_contract(payload: dict[str, Any]) -> None:
    """Assert exact wire JSON keys and primitive types independently of server models."""
    assert set(payload.keys()) == WIRE_STATE_KEYS
    assert isinstance(payload["version"], str)

    audio = payload["audio"]
    assert set(audio.keys()) == WIRE_AUDIO_KEYS
    assert isinstance(audio["supported"], bool)
    assert isinstance(audio["volume"], int) and 0 <= audio["volume"] <= 100
    assert isinstance(audio["muted"], bool)
    assert isinstance(audio["mic_muted"], bool)
    assert isinstance(audio["output_device"], str)
    assert isinstance(audio["output_devices"], list)

    media = payload["media"]
    assert set(media.keys()) == WIRE_MEDIA_KEYS
    assert isinstance(media["supported"], bool)
    assert isinstance(media["is_playing"], bool)
    assert isinstance(media["status"], str)
    assert isinstance(media["title"], str)
    assert isinstance(media["has_session"], bool)

    lang = payload["language"]
    assert set(lang.keys()) == WIRE_LANGUAGE_KEYS
    assert isinstance(lang["supported"], bool)
    assert isinstance(lang["current"], str)
    assert isinstance(lang["layouts"], list)

    tel = payload["telemetry"]
    assert set(tel.keys()) == WIRE_TELEMETRY_KEYS
    assert isinstance(tel["cpu_percent"], int)
    assert isinstance(tel["ram_percent"], int)

    ctx = payload["context"]
    assert set(ctx.keys()) == WIRE_CONTEXT_KEYS
    assert isinstance(ctx["process"], str)
    assert isinstance(ctx["title"], str)
    assert isinstance(ctx["active_profile"], str)
    assert ctx["mode"] in {"auto", "manual"}
    assert isinstance(ctx["supported"], bool)


def _assert_wire_ws_envelope(msg: dict[str, Any]) -> None:
    assert set(msg.keys()) == WIRE_ENVELOPE_KEYS
    assert msg["type"] == "state"
    _assert_wire_state_contract(msg["data"])


def _make_mock_backends() -> PlatformBackends:
    mock_audio = MagicMock()
    mock_audio.get_state.return_value = AudioState(
        supported=True,
        volume=65,
        muted=False,
        mic_muted=False,
        output_device="Speakers",
        output_devices=["Speakers"],
    )
    mock_audio.set_volume.side_effect = lambda level: AudioState(
        supported=True,
        volume=level,
        muted=False,
        mic_muted=False,
        output_device="Speakers",
        output_devices=["Speakers"],
    )
    mock_audio.toggle_mute.return_value = AudioState(
        supported=True,
        volume=65,
        muted=True,
        mic_muted=False,
        output_device="Speakers",
        output_devices=["Speakers"],
    )
    mock_audio.step_volume.return_value = AudioState(
        supported=True,
        volume=70,
        muted=False,
        mic_muted=False,
        output_device="Speakers",
        output_devices=["Speakers"],
    )
    mock_audio.toggle_mic_mute.return_value = AudioState(
        supported=True,
        volume=65,
        muted=False,
        mic_muted=True,
        output_device="Speakers",
        output_devices=["Speakers"],
    )
    mock_audio.cycle_output_device.return_value = AudioState(
        supported=True,
        volume=65,
        muted=False,
        mic_muted=False,
        output_device="Headphones",
        output_devices=["Speakers", "Headphones"],
    )

    mock_media = MagicMock()
    mock_media.get_state = AsyncMock(
        return_value=MediaState(
            supported=True,
            is_playing=False,
            status="paused",
            title="",
            has_session=False,
        )
    )
    mock_media.toggle_play_pause = AsyncMock(
        return_value=MediaState(
            supported=True,
            is_playing=True,
            status="playing",
            title="Demo",
            has_session=True,
        )
    )
    mock_media.next_track = AsyncMock(
        return_value=MediaState(
            supported=True,
            is_playing=True,
            status="playing",
            title="Next",
            has_session=True,
        )
    )
    mock_media.prev_track = AsyncMock(
        return_value=MediaState(
            supported=True,
            is_playing=True,
            status="playing",
            title="Prev",
            has_session=True,
        )
    )

    mock_monitor = MagicMock()
    mock_monitor.supports_foreground = True
    mock_monitor.get_telemetry.return_value = TelemetryState(cpu_percent=18, ram_percent=44)
    mock_monitor.get_foreground_app.return_value = ForegroundApp(process="", title="")

    mock_language = MagicMock()
    mock_language.get_state.return_value = LanguageState(
        supported=True, current="EN", layouts=["EN", "HE"]
    )
    mock_language.cycle_language.return_value = LanguageState(
        supported=True, current="HE", layouts=["EN", "HE"]
    )
    mock_language.set_language.side_effect = lambda code: LanguageState(
        supported=True, current=code.upper(), layouts=["EN", "HE"]
    )

    return PlatformBackends(
        audio=mock_audio,
        media=mock_media,
        language=mock_language,
        monitor=mock_monitor,
    )


@pytest.fixture
def test_app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> FastAPI:
    cfg_path = tmp_path / "config.json"
    cfg_path.write_text(json.dumps(FIXTURE_CONFIG), encoding="utf-8")
    monkeypatch.setenv("POCKET_DECK_TOKEN", TEST_TOKEN)
    return create_app(
        settings=AppSettings(
            config_path=cfg_path,
            token_file=tmp_path / ".pocket_deck_token",
            enable_monitor_loop=False,
            print_banner=False,
        ),
        backends=_make_mock_backends(),
    )


@pytest.fixture
def client(test_app: FastAPI) -> Iterator[TestClient]:
    with TestClient(test_app) as test_client:
        yield test_client


def test_unauthenticated_requests_rejected(client: TestClient) -> None:
    assert client.get("/api/config").status_code == 401
    assert client.get("/api/state").status_code == 401
    assert client.post("/api/trigger/open_docs").status_code == 401


def test_openapi_and_docs_disabled_by_default_and_opt_in(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for path in ("/docs", "/redoc", "/openapi.json"):
        assert client.get(path).status_code == 404
        assert client.get(path, headers=AUTH_HEADERS).status_code == 404

    monkeypatch.setenv("POCKET_DECK_TOKEN", TEST_TOKEN)
    cfg_path = tmp_path / "config.json"
    cfg_path.write_text(json.dumps(FIXTURE_CONFIG), encoding="utf-8")
    docs_app = create_app(
        settings=AppSettings(
            config_path=cfg_path,
            token_file=tmp_path / ".pocket_deck_token",
            enable_monitor_loop=False,
            print_banner=False,
            expose_docs=True,
        ),
        backends=_make_mock_backends(),
    )
    with TestClient(docs_app) as docs_client:
        assert docs_client.get("/docs").status_code == 200
        assert docs_client.get("/redoc").status_code == 200
        openapi = docs_client.get("/openapi.json")
        assert openapi.status_code == 200
        assert "/api/state" in openapi.json()["paths"]


def test_csrf_header_enforced_on_mutations(client: TestClient) -> None:
    bearer_only = {"Authorization": f"Bearer {TEST_TOKEN}"}
    res = client.post("/api/trigger/open_docs", headers=bearer_only)
    assert res.status_code == 403


def test_authenticated_config_state_and_telemetry(client: TestClient) -> None:
    cfg_res = client.get("/api/config", headers=AUTH_HEADERS)
    assert cfg_res.status_code == 200
    cfg_body = cfg_res.json()
    assert [b["id"] for b in cfg_body["buttons"]] == ["open_docs"]
    assert "cursor" in cfg_body["profiles"]

    state_res = client.get("/api/state", headers=AUTH_HEADERS)
    assert state_res.status_code == 200
    raw = state_res.json()
    _assert_wire_state_contract(raw)
    assert raw["version"] == APP_VERSION
    assert raw["telemetry"] == {"cpu_percent": 18, "ram_percent": 44}
    assert raw["language"]["current"] == "EN"


def test_profile_manual_override_and_invalid_profile(client: TestClient) -> None:
    pin_res = client.post("/api/context/profile/cursor", headers=AUTH_HEADERS)
    assert pin_res.status_code == 200
    assert pin_res.json()["context"]["mode"] == "manual"
    assert pin_res.json()["context"]["active_profile"] == "cursor"

    auto_res = client.post("/api/context/profile/auto", headers=AUTH_HEADERS)
    assert auto_res.status_code == 200
    assert auto_res.json()["context"]["mode"] == "auto"

    bad_res = client.post("/api/context/profile/unknown_app", headers=AUTH_HEADERS)
    assert bad_res.status_code == 404


def test_manual_pin_not_overwritten_by_foreground_poll(test_app: FastAPI) -> None:
    runtime: AppRuntime = test_app.state.runtime
    cfg = runtime.load_config()
    runtime.state.context.mode = "manual"
    runtime.state.context.active_profile = "default"

    _, pref_lang = runtime.apply_foreground_context(
        cfg, ForegroundApp(process="cursor.exe", title="server.py")
    )
    assert runtime.state.context.mode == "manual"
    assert runtime.state.context.active_profile == "default"
    assert pref_lang is None


def test_config_reload_keeps_cache_when_file_corrupted(tmp_path: Path) -> None:
    temp_cfg = tmp_path / "config.json"
    temp_cfg.write_text(json.dumps(FIXTURE_CONFIG), encoding="utf-8")
    app = create_app(
        settings=AppSettings(
            config_path=temp_cfg,
            token_file=tmp_path / ".pocket_deck_token",
            enable_monitor_loop=False,
            print_banner=False,
        ),
        backends=_make_mock_backends(),
    )
    runtime: AppRuntime = app.state.runtime

    loaded = runtime.load_config(fallback_to_cache=True)
    assert loaded.buttons[0].id == "open_docs"

    temp_cfg.write_text("{broken-json", encoding="utf-8")
    fallback = runtime.load_config(fallback_to_cache=True)
    assert fallback.buttons[0].id == "open_docs"

    with pytest.raises(json.JSONDecodeError):
        runtime.load_config(fallback_to_cache=False)


def test_broadcast_drops_slow_client_without_blocking_fast_client(tmp_path: Path) -> None:
    app = create_app(
        settings=AppSettings(
            config_path=tmp_path / "missing.json",
            token_file=tmp_path / ".pocket_deck_token",
            ws_send_timeout_sec=0.05,
            enable_monitor_loop=False,
            print_banner=False,
        ),
        backends=_make_mock_backends(),
    )
    runtime: AppRuntime = app.state.runtime

    fast_ws = MagicMock(spec=WebSocket)
    fast_ws.send_text = AsyncMock(return_value=None)

    async def slow_send(_: str) -> None:
        await asyncio.sleep(0.3)

    slow_ws = MagicMock(spec=WebSocket)
    slow_ws.send_text = AsyncMock(side_effect=slow_send)

    runtime.clients.add(fast_ws)
    runtime.clients.add(slow_ws)
    asyncio.run(runtime.broadcast_state())

    assert fast_ws.send_text.await_count == 1
    assert fast_ws in runtime.clients
    assert slow_ws not in runtime.clients


def test_websocket_authentication_and_wire_contract(client: TestClient) -> None:
    with pytest.raises(WebSocketDisconnect) as exc_info:
        with client.websocket_connect("/ws?token=wrong-token") as ws:
            ws.receive_text()
    assert exc_info.value.code == 1008

    rest_raw = client.get("/api/state", headers=AUTH_HEADERS).json()
    _assert_wire_state_contract(rest_raw)

    with client.websocket_connect(f"/ws?token={TEST_TOKEN}") as ws:
        initial_msg = ws.receive_json()
        _assert_wire_ws_envelope(initial_msg)
        assert initial_msg["data"] == rest_raw

        vol_res = client.post("/api/volume/35", headers=AUTH_HEADERS)
        assert vol_res.status_code == 200
        pushed_msg = ws.receive_json()
        _assert_wire_ws_envelope(pushed_msg)
        assert pushed_msg["data"]["audio"]["volume"] == 35
        assert pushed_msg["data"]["version"] == APP_VERSION


def test_unknown_button_404(client: TestClient) -> None:
    res = client.post("/api/trigger/does_not_exist", headers=AUTH_HEADERS)
    assert res.status_code == 404


@patch("pocket_deck.registry.execute_action")
def test_valid_button_dispatched(mock_exec: MagicMock, client: TestClient) -> None:
    res = client.post("/api/trigger/open_docs", headers=AUTH_HEADERS)
    assert res.status_code == 200
    mock_exec.assert_called_once()


def test_hardware_audio_media_and_language_commands(client: TestClient) -> None:
    vol_res = client.post("/api/volume/42", headers=AUTH_HEADERS)
    assert vol_res.status_code == 200
    assert vol_res.json()["audio"]["volume"] == 42

    assert client.post("/api/volume/150", headers=AUTH_HEADERS).status_code == 422
    assert client.post("/api/volume/-1", headers=AUTH_HEADERS).status_code == 422
    assert client.post("/api/volume/loud", headers=AUTH_HEADERS).status_code == 422
    assert client.post("/api/audio/mic-mute", headers=AUTH_HEADERS).status_code == 200
    assert client.post("/api/audio/switch-output", headers=AUTH_HEADERS).status_code == 200
    assert client.post("/api/trigger/media_play", headers=AUTH_HEADERS).status_code == 200

    lang_res = client.post("/api/language/cycle", headers=AUTH_HEADERS)
    assert lang_res.status_code == 200
    assert lang_res.json()["language"]["current"] == "HE"


@patch("pocket_deck.registry.execute_action", side_effect=RuntimeError("sensitive-internal-detail"))
def test_trigger_unexpected_error_hides_internal_details(_: MagicMock, client: TestClient) -> None:
    res = client.post("/api/trigger/open_docs", headers=AUTH_HEADERS)
    assert res.status_code == 500
    assert res.json()["detail"] == "Internal action execution error"
    assert "sensitive-internal-detail" not in res.text


@patch("pocket_deck.registry.execute_action", side_effect=KeyError("secret_internal_key"))
def test_trigger_internal_keyerror_returns_500_not_404(_: MagicMock, client: TestClient) -> None:
    res = client.post("/api/trigger/open_docs", headers=AUTH_HEADERS)
    assert res.status_code == 500
    assert res.json()["detail"] == "Internal action execution error"
    assert "secret_internal_key" not in res.text


def test_non_ascii_http_and_websocket_tokens_rejected_cleanly(client: TestClient) -> None:
    latin1_token = chr(0xE9) * 32
    latin1_bearer = f"Bearer {latin1_token}".encode("latin-1")
    res = client.get("/api/state", headers={b"authorization": latin1_bearer})
    assert res.status_code == 401

    with pytest.raises(WebSocketDisconnect) as exc_info:
        hebrew_token = chr(0x5D0) * 32
        with client.websocket_connect(f"/ws?token={hebrew_token}") as ws:
            ws.receive_text()
    assert exc_info.value.code == 1008


def test_lifespan_fails_fast_on_short_env_token_even_without_stdout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("POCKET_DECK_TOKEN", "too-short")
    monkeypatch.setattr(sys, "stdout", None)
    app = create_app(
        settings=AppSettings(
            config_path=tmp_path / "missing.json",
            token_file=tmp_path / ".pocket_deck_token",
            enable_monitor_loop=False,
            print_banner=True,
        ),
        backends=_make_mock_backends(),
    )
    with pytest.raises(ValueError, match="at least 24"):
        with TestClient(app):
            pass


def test_multiple_create_app_instances_have_isolated_state_and_static_assets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("POCKET_DECK_TOKEN", TEST_TOKEN)
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps(FIXTURE_CONFIG), encoding="utf-8")

    app_a = create_app(
        settings=AppSettings(
            config_path=cfg,
            token_file=tmp_path / "tok_a",
            enable_monitor_loop=False,
            print_banner=False,
        ),
        backends=_make_mock_backends(),
    )
    app_b = create_app(
        settings=AppSettings(
            config_path=cfg,
            token_file=tmp_path / "tok_b",
            enable_monitor_loop=False,
            print_banner=False,
        ),
        backends=_make_mock_backends(),
    )

    with TestClient(app_a) as client_a, TestClient(app_b) as client_b:
        assert client_a.get("/").status_code == 200
        assert client_b.get("/static/vendor/lucide.min.js").status_code == 200
        assert client_a.post("/api/context/profile/cursor", headers=AUTH_HEADERS).status_code == 200
        assert client_a.post("/api/volume/20", headers=AUTH_HEADERS).status_code == 200

        state_b = client_b.get("/api/state", headers=AUTH_HEADERS).json()
        _assert_wire_state_contract(state_b)
        assert state_b["context"]["mode"] == "auto"
        assert state_b["context"]["active_profile"] == "default"
        assert state_b["audio"]["volume"] == 65


def test_app_settings_is_frozen() -> None:
    settings = AppSettings(bind_host="127.0.0.1", port=9000)
    with pytest.raises(FrozenInstanceError):
        cast(Any, settings).port = 9001


def test_unsupported_platform_controls_return_501_and_match_ws_contract(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("pocket_deck.backends.pactl_available", lambda: False)
    monkeypatch.setattr("pocket_deck.backends.jeepney_available", lambda: False)
    monkeypatch.setenv("POCKET_DECK_TOKEN", TEST_TOKEN)
    monkeypatch.delenv("DISPLAY", raising=False)
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps(FIXTURE_CONFIG), encoding="utf-8")

    app = create_app(
        settings=AppSettings(
            config_path=cfg,
            token_file=tmp_path / ".pocket_deck_token",
            enable_monitor_loop=False,
            print_banner=False,
        ),
        backends=build_default_backends("linux"),
    )
    with TestClient(app) as linux_client:
        state_res = linux_client.get("/api/state", headers=AUTH_HEADERS)
        assert state_res.status_code == 200
        raw_state = state_res.json()
        _assert_wire_state_contract(raw_state)
        assert raw_state["audio"]["supported"] is False
        assert raw_state["media"]["supported"] is False
        assert raw_state["media"]["status"] == "unavailable"
        assert raw_state["language"]["supported"] is False
        assert raw_state["context"]["supported"] is False

        with linux_client.websocket_connect(f"/ws?token={TEST_TOKEN}") as ws:
            ws_msg = ws.receive_json()
            _assert_wire_ws_envelope(ws_msg)
            assert ws_msg["data"]["audio"]["supported"] is False
            assert ws_msg["data"]["context"]["supported"] is False

        for endpoint in (
            "/api/volume/50",
            "/api/audio/mic-mute",
            "/api/audio/switch-output",
            "/api/language/cycle",
            "/api/trigger/vol_up",
            "/api/trigger/vol_down",
            "/api/trigger/vol_mute",
            "/api/trigger/media_play",
            "/api/trigger/media_next",
            "/api/trigger/media_prev",
            "/api/trigger/lang_cycle",
        ):
            res = linux_client.post(endpoint, headers=AUTH_HEADERS)
            assert res.status_code == 501, f"Expected 501 for {endpoint}, got {res.status_code}"

        html = linux_client.get("/").text
        css_res = linux_client.get("/static/styles.css")
        js_res = linux_client.get("/static/app.js")
        assert css_res.status_code == 200
        assert js_res.status_code == 200
        html = f"{html}\n{css_res.text}\n{js_res.text}"
        assert "control-unsupported" in html
        assert "res.status === 501" in html


def test_poll_system_once_broadcasts_on_change_applies_preferred_language_and_respects_manual_pin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("POCKET_DECK_TOKEN", TEST_TOKEN)
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps(FIXTURE_CONFIG), encoding="utf-8")
    backends = _make_mock_backends()
    mock_monitor = cast(MagicMock, backends.monitor)
    mock_language = cast(MagicMock, backends.language)

    app = create_app(
        settings=AppSettings(
            config_path=cfg,
            token_file=tmp_path / ".pocket_deck_token",
            enable_monitor_loop=False,
            print_banner=False,
        ),
        backends=backends,
    )
    runtime: AppRuntime = app.state.runtime
    ws = MagicMock(spec=WebSocket)
    ws.send_text = AsyncMock(return_value=None)
    runtime.clients.add(ws)

    asyncio.run(runtime.poll_system_once())
    assert ws.send_text.await_count == 1
    first_msg = json.loads(ws.send_text.call_args.args[0])
    _assert_wire_ws_envelope(first_msg)
    assert first_msg["data"]["audio"]["volume"] == 65

    asyncio.run(runtime.poll_system_once())
    assert ws.send_text.await_count == 1

    mock_monitor.get_foreground_app.return_value = ForegroundApp(
        process="cursor.exe", title="server.py"
    )
    asyncio.run(runtime.poll_system_once())
    assert runtime.state.context.active_profile == "cursor"
    mock_language.set_language.assert_called_once_with("en")
    assert ws.send_text.await_count == 2

    mock_language.set_language.reset_mock()
    runtime.state.context.mode = "manual"
    runtime.state.context.active_profile = "default"
    mock_monitor.get_foreground_app.return_value = ForegroundApp(
        process="cursor.exe", title="models.py"
    )
    asyncio.run(runtime.poll_system_once())
    assert runtime.state.context.mode == "manual"
    assert runtime.state.context.active_profile == "default"
    mock_language.set_language.assert_not_called()
    assert ws.send_text.await_count == 3


def test_poll_system_once_tolerates_unsupported_language_on_profile_switch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("POCKET_DECK_TOKEN", TEST_TOKEN)
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps(FIXTURE_CONFIG), encoding="utf-8")
    backends = _make_mock_backends()
    mock_monitor = cast(MagicMock, backends.monitor)
    mock_language = cast(MagicMock, backends.language)
    mock_language.set_language.side_effect = UnsupportedPlatformError("no layout control")
    mock_monitor.get_foreground_app.return_value = ForegroundApp(
        process="cursor.exe", title="app.py"
    )

    app = create_app(
        settings=AppSettings(
            config_path=cfg,
            token_file=tmp_path / ".pocket_deck_token",
            enable_monitor_loop=False,
            print_banner=False,
        ),
        backends=backends,
    )
    runtime: AppRuntime = app.state.runtime
    asyncio.run(runtime.poll_system_once())
    assert runtime.state.context.active_profile == "cursor"


def test_system_monitor_loop_survives_unhandled_exception(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv("POCKET_DECK_TOKEN", TEST_TOKEN)
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps(FIXTURE_CONFIG), encoding="utf-8")
    backends = _make_mock_backends()

    app = create_app(
        settings=AppSettings(
            config_path=cfg,
            token_file=tmp_path / ".pocket_deck_token",
            poll_interval_sec=0.01,
            enable_monitor_loop=False,
            print_banner=False,
        ),
        backends=backends,
    )
    runtime: AppRuntime = app.state.runtime

    calls = 0
    recovered = asyncio.Event()

    async def flaky_poll() -> None:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("transient backend failure")
        recovered.set()

    monkeypatch.setattr(runtime, "poll_system_once", flaky_poll)

    async def _run_loop_until_recovery() -> None:
        task = asyncio.create_task(runtime.system_monitor_loop())
        try:
            await asyncio.wait_for(recovered.wait(), timeout=1.0)
        finally:
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task

    with caplog.at_level(logging.ERROR, logger="pocket_deck.server"):
        asyncio.run(_run_loop_until_recovery())

    assert calls >= 2
    assert "Unhandled error during system monitor tick" in caplog.text


def test_security_headers_and_strict_csp(tmp_path: Path) -> None:
    token_file = tmp_path / "token"
    token_file.write_text(TEST_TOKEN, encoding="utf-8")
    app = create_app(
        settings=AppSettings(
            config_path=tmp_path / "config.json",
            token_file=token_file,
            enable_monitor_loop=False,
            print_banner=False,
        )
    )
    with TestClient(app) as client:
        res = client.get("/")
        assert res.status_code == 200
        assert res.headers["x-content-type-options"] == "nosniff"
        assert res.headers["referrer-policy"] == "no-referrer"
        assert res.headers["x-frame-options"] == "DENY"
        assert "permissions-policy" in res.headers
        csp = res.headers["content-security-policy"]
        assert "script-src 'self'" in csp
        assert "style-src 'self'" in csp
        assert "connect-src 'self'" in csp
        assert "ws:" not in csp
        assert "wss:" not in csp
        assert "unsafe-inline" not in csp
        assert "onclick=" not in res.text
        assert "style=" not in res.text
        api_res = client.get("/api/config", headers=AUTH_HEADERS)
        assert api_res.status_code == 200
        assert api_res.headers["cache-control"] == "no-store"


def test_websocket_subprotocol_auth(tmp_path: Path) -> None:
    token_file = tmp_path / "token"
    token_file.write_text(TEST_TOKEN, encoding="utf-8")
    app = create_app(
        settings=AppSettings(
            config_path=tmp_path / "config.json",
            token_file=token_file,
            enable_monitor_loop=False,
            print_banner=False,
        )
    )
    with TestClient(app) as client:
        with client.websocket_connect(
            "/ws",
            subprotocols=["pocket-deck", f"pocket-deck.token.{TEST_TOKEN}"],
        ) as ws:
            payload = json.loads(ws.receive_text())
            assert payload["type"] == "state"
        with pytest.raises(WebSocketDisconnect) as exc_info:
            with client.websocket_connect(
                "/ws",
                subprotocols=["pocket-deck", "pocket-deck.token.wrong-token-value-123456"],
            ) as ws:
                ws.receive_text()
        assert exc_info.value.code == 1008


def test_uvicorn_loggers_redact_query_token(caplog: pytest.LogCaptureFixture) -> None:
    from pocket_deck.security import install_uvicorn_token_redaction

    install_uvicorn_token_redaction()
    secret = "super_secret_pairing_token_123456"
    for logger_name in ("uvicorn.access", "uvicorn.error"):
        caplog.clear()
        target = logging.getLogger(logger_name)
        with caplog.at_level(logging.INFO, logger=logger_name):
            target.info(
                "WebSocket %s [accepted]",
                f"/ws?token={secret}&foo=bar",
            )
        assert secret not in caplog.text
        assert "token=[REDACTED]&foo=bar" in caplog.text


def test_uvicorn_e2e_websocket_redacts_query_token(tmp_path: Path) -> None:
    import socket

    import uvicorn
    import websockets

    from pocket_deck.security import install_uvicorn_token_redaction

    class _CaptureHandler(logging.Handler):
        def __init__(self) -> None:
            super().__init__()
            self.lines: list[str] = []

        def emit(self, record: logging.LogRecord) -> None:
            self.lines.append(self.format(record))

    secret = "e2e_uvicorn_secret_token_9876543210"
    token_file = tmp_path / "token"
    token_file.write_text(secret, encoding="utf-8")
    app = create_app(
        settings=AppSettings(
            config_path=tmp_path / "config.json",
            token_file=token_file,
            enable_monitor_loop=False,
            print_banner=False,
        ),
        backends=_make_mock_backends(),
    )

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]

    install_uvicorn_token_redaction()
    capture = _CaptureHandler()

    async def _run() -> None:
        config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="info")
        server = uvicorn.Server(config)
        task = asyncio.create_task(server.serve())
        for _ in range(100):
            if server.started:
                break
            await asyncio.sleep(0.05)
        assert server.started
        loggers = [logging.getLogger("uvicorn.access"), logging.getLogger("uvicorn.error")]
        for lg in loggers:
            lg.addHandler(capture)
        try:
            async with websockets.connect(f"ws://127.0.0.1:{port}/ws?token={secret}") as ws_query:
                msg = json.loads(await ws_query.recv())
                assert msg["type"] == "state"

            async with websockets.connect(
                f"ws://127.0.0.1:{port}/ws",
                subprotocols=cast(Any, ["pocket-deck", f"pocket-deck.token.{secret}"]),
            ) as ws_proto:
                assert ws_proto.subprotocol == "pocket-deck"
                msg2 = json.loads(await ws_proto.recv())
                assert msg2["type"] == "state"
        finally:
            for lg in loggers:
                lg.removeHandler(capture)
            server.should_exit = True
            await task

    asyncio.run(_run())
    joined = "\n".join(capture.lines)
    assert secret not in joined
    assert "token=[REDACTED]" in joined


def test_frontend_backend_contract() -> None:
    import re
    from pathlib import Path

    from fastapi.routing import APIRoute

    from pocket_deck.security import CUSTOM_CLIENT_HEADER
    from pocket_deck.server import create_app

    static_dir = Path(__file__).resolve().parents[1] / "src" / "pocket_deck" / "static"
    app_js = (static_dir / "app.js").read_text(encoding="utf-8")
    index_html = (static_dir / "index.html").read_text(encoding="utf-8")

    # 1. Anti-CSRF header name and value must match security.py
    expected_csrf = f'"X-PocketDeck-Client": "{CUSTOM_CLIENT_HEADER}"'
    assert expected_csrf in app_js, f"Missing or mismatched anti-CSRF header: {expected_csrf}"

    # 2. Every /api/... path referenced in app.js must match a registered FastAPI route
    app = create_app()
    registered_routes = {
        re.sub(r"\{[^}]+\}", "{param}", route.path)
        for route in app.routes
        if isinstance(route, APIRoute) and route.path.startswith("/api/")
    }
    js_api_paths = {
        re.sub(r"\$\{[^}]+\}", "{param}", m.group(1))
        for m in re.finditer(r"""["'`](/api/[^"'`?]+)""", app_js)
    }
    assert js_api_paths, "Expected at least one /api/ path in app.js"
    missing_routes = js_api_paths - registered_routes
    assert not missing_routes, (
        f"app.js references unregistered API routes: {sorted(missing_routes)}"
    )

    # 3. Every getElementById("...") in app.js must exist in index.html
    html_ids = set(re.findall(r"""\bid=["']([^"']+)["']""", index_html))
    js_ids = set(re.findall(r"""getElementById\(["']([^"']+)["']\)""", app_js))
    assert js_ids, "Expected at least one getElementById call in app.js"
    missing_ids = js_ids - html_ids
    assert not missing_ids, f"app.js references missing HTML IDs: {sorted(missing_ids)}"

    # 4. Every button field read by app.js must exist in ButtonConfig schema
    from pocket_deck.models import ButtonConfig

    js_btn_fields = set(re.findall(r"\b(?:btnData|keyData)\.([a-zA-Z_][a-zA-Z0-9_]*)", app_js))
    assert js_btn_fields, "Expected app.js to read ButtonConfig fields"
    missing_fields = js_btn_fields - set(ButtonConfig.model_fields.keys())
    assert not missing_fields, (
        f"app.js reads ButtonConfig fields missing from schema: {sorted(missing_fields)}"
    )


def test_trigger_invalid_mode_returns_422(client: TestClient) -> None:
    res = client.post("/api/trigger/open_gemini?mode=invalid", headers=AUTH_HEADERS)
    assert res.status_code == 422


def test_hotkey_without_keyboard_simulation_returns_501_and_server_keeps_serving(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from pocket_deck import actions
    from pocket_deck.backends.protocols import UnsupportedPlatformError

    def broken_loader() -> Any:
        raise UnsupportedPlatformError("Keyboard simulation is not available on this host.")

    monkeypatch.setattr(actions, "OS_NAME", "linux")
    monkeypatch.setattr(actions, "_get_pyautogui", broken_loader)

    res = client.post("/api/trigger/ide_palette", headers=AUTH_HEADERS)
    assert res.status_code == 501
    assert "Keyboard simulation is not available" in res.json()["detail"]

    assert client.get("/api/state", headers=AUTH_HEADERS).status_code == 200
