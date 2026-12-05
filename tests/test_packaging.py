import os
import sys
from importlib.resources import files
from pathlib import Path
from unittest.mock import patch

import pytest

from pocket_deck import __version__, cli, paths, security, server


def test_package_resources_exist() -> None:
    pkg = files("pocket_deck")
    assert pkg.joinpath("default_config.json").is_file()
    assert pkg.joinpath("static/index.html").is_file()
    assert pkg.joinpath("static/vendor/lucide.min.js").is_file()


def test_single_source_version_matches_server() -> None:
    assert server.APP_VERSION == __version__
    assert __version__ != "0.0.0+unknown"


def test_load_config_falls_back_to_packaged_default(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    missing = tmp_path / "does_not_exist.json"
    monkeypatch.setattr(server, "CONFIG_PATH", missing)
    monkeypatch.setattr(server, "_config_cache", None)
    monkeypatch.setattr(server, "_default_config_cache", None)

    cfg = server.load_config()
    assert len(cfg.buttons) > 0


def test_user_paths_are_independent_of_cwd(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("POCKET_DECK_CONFIG", raising=False)
    monkeypatch.delenv("POCKET_DECK_TOKEN_FILE", raising=False)
    if os.name == "nt":
        monkeypatch.setenv("APPDATA", str(tmp_path / "roaming"))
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
    assert cfg_a.parent == tok_a.parent


def test_user_paths_respect_env_overrides(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    custom_cfg = tmp_path / "custom.json"
    custom_tok = tmp_path / "custom.token"
    monkeypatch.setenv("POCKET_DECK_CONFIG", str(custom_cfg))
    monkeypatch.setenv("POCKET_DECK_TOKEN_FILE", str(custom_tok))

    assert paths.resolve_config_path() == custom_cfg
    assert paths.resolve_token_file() == custom_tok


def test_pairing_host_matches_bind_host_and_cli_detection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert security.resolve_pairing_host("127.0.0.1", "192.168.1.50") == "127.0.0.1"
    assert security.resolve_pairing_host("0.0.0.0", "192.168.1.50") == "192.168.1.50"
    assert security.resolve_pairing_host("::", "192.168.1.50") == "192.168.1.50"
    assert security.resolve_pairing_host("::1", "192.168.1.50") == "[::1]"

    monkeypatch.delenv("POCKET_DECK_HOST", raising=False)
    monkeypatch.setattr(sys, "argv", ["pocket-deck", "--host", "127.0.0.1"])
    assert security.detect_listen_host() == "127.0.0.1"

    monkeypatch.setenv("POCKET_DECK_HOST", "192.168.1.25")
    assert security.detect_listen_host() == "192.168.1.25"


def test_cli_parser_and_main_wiring(monkeypatch: pytest.MonkeyPatch) -> None:
    parser = cli.build_parser()
    defaults = parser.parse_args([])
    assert defaults.host == "0.0.0.0"
    assert defaults.port == 8000
    assert defaults.config is None

    with patch("pocket_deck.cli.uvicorn.run") as mock_run:
        cli.main(
            [
                "--host",
                "127.0.0.1",
                "--port",
                "9090",
                "--config",
                "my.json",
                "--token-file",
                "my.tok",
            ]
        )
        mock_run.assert_called_once_with("pocket_deck.server:app", host="127.0.0.1", port=9090)

    assert os.environ["POCKET_DECK_HOST"] == "127.0.0.1"
    assert os.environ["POCKET_DECK_PORT"] == "9090"
    assert os.environ["POCKET_DECK_CONFIG"] == "my.json"
    assert os.environ["POCKET_DECK_TOKEN_FILE"] == "my.tok"
