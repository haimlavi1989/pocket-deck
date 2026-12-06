import argparse
import logging
import os
import sys
from collections.abc import Sequence
from importlib.resources import files
from pathlib import Path

import uvicorn

from pocket_deck.paths import ensure_dir, resolve_config_path
from pocket_deck.security import TokenManager, install_uvicorn_token_redaction
from pocket_deck.server import AppSettings, create_app


def _configure_logging(level: str | None = None) -> None:
    raw = level if level else (os.getenv("POCKET_DECK_LOG_LEVEL") or "INFO")
    logging.basicConfig(
        level=raw.upper(),
        format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
    )
    install_uvicorn_token_redaction()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pocket-deck",
        description="Run the Pocket Deck local-network control server.",
        epilog="Subcommands:\n  pocket-deck init-config [--config PATH] [--force]",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--host", default="0.0.0.0", help="Bind host address (default: 0.0.0.0)")
    parser.add_argument(
        "--port", "-p", type=int, default=8000, help="Bind TCP port (default: 8000)"
    )
    parser.add_argument("--config", default=None, help="Path to config.json")
    parser.add_argument("--token-file", default=None, help="Path to pairing token file")
    parser.add_argument(
        "--log-level",
        default=None,
        help="Logging level (default: POCKET_DECK_LOG_LEVEL or INFO)",
    )
    parser.add_argument(
        "--expose-docs",
        action="store_true",
        help="Expose /docs, /redoc, and /openapi.json without authentication (off by default)",
    )
    return parser


def build_init_config_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pocket-deck init-config",
        description="Write a customizable copy of the default config.json to disk.",
    )
    parser.add_argument(
        "--config",
        default=None,
        help="Destination path (default: user config directory)",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Overwrite an existing config file",
    )
    return parser


def init_config(target_path: Path | None = None, *, force: bool = False) -> Path:
    dest = target_path.expanduser() if target_path is not None else resolve_config_path()
    if dest.exists() and not force:
        raise FileExistsError(f"Config file already exists at {dest}. Pass --force to overwrite.")
    ensure_dir(dest.parent, private=False)
    default_text = files("pocket_deck").joinpath("default_config.json").read_text(encoding="utf-8")
    dest.write_text(default_text, encoding="utf-8")
    return dest


def main(argv: Sequence[str] | None = None) -> None:
    raw_args = list(sys.argv[1:] if argv is None else argv)
    if raw_args and raw_args[0] == "init-config":
        init_args = build_init_config_parser().parse_args(raw_args[1:])
        target = Path(init_args.config) if init_args.config else None
        try:
            written = init_config(target, force=bool(init_args.force))
        except FileExistsError as exc:
            print(str(exc), file=sys.stderr)
            raise SystemExit(1) from exc
        print(f"Wrote default config to {written}")
        return

    args = build_parser().parse_args(raw_args)
    _configure_logging(args.log_level)
    settings = AppSettings(
        config_path=Path(args.config).expanduser() if args.config else None,
        token_file=Path(args.token_file).expanduser() if args.token_file else None,
        bind_host=str(args.host),
        port=int(args.port),
        expose_docs=bool(args.expose_docs),
    )
    try:
        TokenManager(token_file=settings.token_file).get_or_create_token()
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc
    app = create_app(settings=settings)
    uvicorn.run(app, host=settings.bind_host, port=settings.port)
