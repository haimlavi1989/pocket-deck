import os
from pathlib import Path

APP_DIR_NAME = "pocket-deck"


def get_user_data_dir() -> Path:
    if os.name == "nt":
        appdata = os.getenv("APPDATA", "").strip()
        if appdata:
            return Path(appdata) / APP_DIR_NAME
        return Path.home() / "AppData" / "Roaming" / APP_DIR_NAME
    xdg = os.getenv("XDG_CONFIG_HOME", "").strip()
    if xdg:
        return Path(xdg) / APP_DIR_NAME
    return Path.home() / ".config" / APP_DIR_NAME


def resolve_config_path() -> Path:
    override = os.getenv("POCKET_DECK_CONFIG", "").strip()
    if override:
        return Path(override).expanduser()
    return get_user_data_dir() / "config.json"


def resolve_token_file() -> Path:
    override = os.getenv("POCKET_DECK_TOKEN_FILE", "").strip()
    if override:
        return Path(override).expanduser()
    return get_user_data_dir() / ".pocket_deck_token"
