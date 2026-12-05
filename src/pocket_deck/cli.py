import argparse
import os
from collections.abc import Sequence

import uvicorn


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pocket-deck",
        description="Run the Pocket Deck local-network control server.",
    )
    parser.add_argument("--host", default="0.0.0.0", help="Bind host address (default: 0.0.0.0)")
    parser.add_argument(
        "--port", "-p", type=int, default=8000, help="Bind TCP port (default: 8000)"
    )
    parser.add_argument("--config", default=None, help="Path to config.json")
    parser.add_argument("--token-file", default=None, help="Path to pairing token file")
    return parser


def main(argv: Sequence[str] | None = None) -> None:
    args = build_parser().parse_args(argv)
    os.environ["POCKET_DECK_HOST"] = args.host
    os.environ["POCKET_DECK_PORT"] = str(args.port)
    if args.config:
        os.environ["POCKET_DECK_CONFIG"] = str(args.config)
    if args.token_file:
        os.environ["POCKET_DECK_TOKEN_FILE"] = str(args.token_file)
    uvicorn.run("pocket_deck.server:app", host=args.host, port=args.port)
