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


def get_local_state_dir() -> Path:
    if os.name == "nt":
        local_appdata = os.getenv("LOCALAPPDATA", "").strip()
        if local_appdata:
            return Path(local_appdata) / APP_DIR_NAME
        return Path.home() / "AppData" / "Local" / APP_DIR_NAME
    return get_user_data_dir()


def ensure_dir(path: Path, *, private: bool = False) -> None:
    existed = path.exists()
    if os.name == "nt":
        path.mkdir(parents=True, exist_ok=True)
        return
    path.mkdir(parents=True, exist_ok=True, mode=0o700 if private else 0o755)
    if private and (not existed or path.name == APP_DIR_NAME):
        os.chmod(path, 0o700)


def resolve_config_path() -> Path:
    override = os.getenv("POCKET_DECK_CONFIG", "").strip()
    if override:
        return Path(override).expanduser()
    return get_user_data_dir() / "config.json"


def resolve_token_file() -> Path:
    override = os.getenv("POCKET_DECK_TOKEN_FILE", "").strip()
    if override:
        return Path(override).expanduser()
    return get_local_state_dir() / ".pocket_deck_token"
