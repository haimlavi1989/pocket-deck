import json
import logging
import os
from importlib.resources import files
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from pocket_deck import __version__, cli, paths, security
from pocket_deck.backends import build_default_backends
from pocket_deck.server import APP_VERSION, AppRuntime, AppSettings, create_app


def test_package_resources_exist() -> None:
    pkg = files("pocket_deck")
    assert pkg.joinpath("default_config.json").is_file()
    assert pkg.joinpath("static/index.html").is_file()
    assert pkg.joinpath("static/vendor/lucide.min.js").is_file()


def test_single_source_version_matches_server() -> None:
    assert APP_VERSION == __version__
    assert __version__ != "0.0.0+unknown"


def test_load_config_falls_back_to_packaged_default(tmp_path: Path) -> None:
    app = create_app(
        settings=AppSettings(
            config_path=tmp_path / "does_not_exist.json",
            token_file=tmp_path / ".pocket_deck_token",
            enable_monitor_loop=False,
            print_banner=False,
        ),
        backends=build_default_backends("linux"),
    )
    runtime: AppRuntime = app.state.runtime
    cfg = runtime.load_config()
    assert len(cfg.buttons) > 0


def test_user_paths_are_independent_of_cwd(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("POCKET_DECK_CONFIG", raising=False)
    monkeypatch.delenv("POCKET_DECK_TOKEN_FILE", raising=False)
    if os.name == "nt":
        monkeypatch.setenv("APPDATA", str(tmp_path / "roaming"))
        monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    else:
        monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))

    dir_a = tmp_path / "a"
    dir_b = tmp_path / "b"
    dir_a.mkdir()
    dir_b.mkdir()

    monkeypatch.chdir(dir_a)
    cfg_a = paths.resolve_config_path()
    tok_a = paths.resolve_token_file()

    monkeypatch.chdir(dir_b)
    cfg_b = paths.resolve_config_path()
    tok_b = paths.resolve_token_file()

    assert cfg_a == cfg_b
    assert tok_a == tok_b
    if os.name == "nt":
        assert cfg_a.parent == tmp_path / "roaming" / "pocket-deck"
        assert tok_a.parent == tmp_path / "local" / "pocket-deck"
    else:
        assert cfg_a.parent == tok_a.parent


def test_user_paths_respect_env_overrides(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    custom_cfg = tmp_path / "custom.json"
    custom_tok = tmp_path / "custom.token"
    monkeypatch.setenv("POCKET_DECK_CONFIG", str(custom_cfg))
    monkeypatch.setenv("POCKET_DECK_TOKEN_FILE", str(custom_tok))

    assert paths.resolve_config_path() == custom_cfg
    assert paths.resolve_token_file() == custom_tok


def test_pairing_host_matches_bind_host() -> None:
    assert security.resolve_pairing_host("127.0.0.1", "192.168.1.50") == "127.0.0.1"
    assert security.resolve_pairing_host("0.0.0.0", "192.168.1.50") == "192.168.1.50"
    assert security.resolve_pairing_host("::", "192.168.1.50") == "192.168.1.50"
    assert security.resolve_pairing_host("::1", "192.168.1.50") == "[::1]"


def test_cli_main_passes_args_directly_to_create_app_without_env_bridge(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for var in (
        "POCKET_DECK_HOST",
        "POCKET_DECK_PORT",
        "POCKET_DECK_CONFIG",
        "POCKET_DECK_TOKEN_FILE",
    ):
        monkeypatch.delenv(var, raising=False)

    fake_app = MagicMock()
    with (
        patch("pocket_deck.cli.create_app", return_value=fake_app) as mock_create,
        patch("pocket_deck.cli.uvicorn.run") as mock_run,
    ):
        cli.main(
            [
                "--host",
                "127.0.0.1",
                "--port",
                "9090",
                "--config",
                str(tmp_path / "my.json"),
                "--token-file",
                str(tmp_path / "my.tok"),
            ]
        )

    expected_settings = AppSettings(
        config_path=tmp_path / "my.json",
        token_file=tmp_path / "my.tok",
        bind_host="127.0.0.1",
        port=9090,
    )
    mock_create.assert_called_once_with(settings=expected_settings)
    mock_run.assert_called_once_with(fake_app, host="127.0.0.1", port=9090)
    assert "POCKET_DECK_HOST" not in os.environ
    assert "POCKET_DECK_PORT" not in os.environ


def test_cli_init_config_writes_default_and_respects_force(tmp_path: Path) -> None:
    dest = tmp_path / "nested" / "config.json"
    cli.main(["init-config", "--config", str(dest)])
    assert dest.is_file()
    parsed = json.loads(dest.read_text(encoding="utf-8"))
    assert len(parsed["buttons"]) > 0

    dest.write_text('{"custom": true}', encoding="utf-8")
    with pytest.raises(SystemExit) as exc_info:
        cli.main(["init-config", "--config", str(dest)])
    assert exc_info.value.code == 1
    assert json.loads(dest.read_text(encoding="utf-8")) == {"custom": True}

    cli.main(["init-config", "--config", str(dest), "--force"])
    assert "buttons" in json.loads(dest.read_text(encoding="utf-8"))


def test_ensure_dir_private_permissions_and_legacy_config_warning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    private_dir = tmp_path / "pocket-deck"
    paths.ensure_dir(private_dir, private=True)
    assert private_dir.is_dir()
    if os.name != "nt":
        assert (private_dir.stat().st_mode & 0o777) == 0o700

    legacy = tmp_path / "config.json"
    legacy.write_text("{}", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    app = create_app(
        settings=AppSettings(
            config_path=tmp_path / "other" / "config.json",
            token_file=tmp_path / ".pocket_deck_token",
            enable_monitor_loop=False,
            print_banner=False,
        ),
        backends=build_default_backends("linux"),
    )
    runtime: AppRuntime = app.state.runtime

    with caplog.at_level(logging.WARNING, logger="pocket_deck.server"):
        runtime.warn_if_legacy_cwd_config_ignored()

    assert "Found legacy" in caplog.text
    assert "--config" in caplog.text
