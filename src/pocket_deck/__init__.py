"""Pocket Deck local-network macro deck and system controller."""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("pocket-deck")
except PackageNotFoundError:
    __version__ = "0.0.0+unknown"

__all__ = ["__version__"]
