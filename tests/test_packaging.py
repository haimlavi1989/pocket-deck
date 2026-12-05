from importlib.resources import files
from pathlib import Path

import pytest

from pocket_deck import cli, server


def test_package_resources_exist() -> None:
    pkg = files("pocket_deck")
    assert pkg.joinpath("default_config.json").is_file()
    assert pkg.joinpath("static/index.html").is_file()
    assert pkg.joinpath("static/vendor/lucide.min.js").is_file()


def test_load_config_falls_back_to_packaged_default(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    missing = tmp_path / "does_not_exist.json"
    monkeypatch.setattr(server, "CONFIG_PATH", missing)
    monkeypatch.setattr(server, "_config_cache", None)
    monkeypatch.setattr(server, "_default_config_cache", None)

    cfg = server.load_config()
    assert len(cfg.buttons) > 0


def test_cli_parser_defaults_and_overrides() -> None:
    parser = cli.build_parser()
    defaults = parser.parse_args([])
    assert defaults.host == "0.0.0.0"
    assert defaults.port == 8000
    assert defaults.config is None

    custom = parser.parse_args(
        ["--host", "127.0.0.1", "--port", "9090", "--config", "my.json", "--token-file", "tok"]
    )
    assert custom.host == "127.0.0.1"
    assert custom.port == 9090
    assert custom.config == "my.json"
    assert custom.token_file == "tok"
