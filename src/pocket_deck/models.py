from typing import Literal
from urllib.parse import urlparse

from pydantic import BaseModel, ConfigDict, Field, model_validator


def _process_key(name: str) -> str:
    """Normalise a process name so ``firefox.exe`` on Windows and ``firefox`` elsewhere match."""
    return name.strip().lower().removesuffix(".exe")


ActionType = Literal["hotkey", "url", "app", "lock", "macro", "language"]
ALLOWED_URL_SCHEMES = frozenset({"http", "https", "ms-settings"})
# Keys of a per-OS payload map, matching ``platform.system().lower()``.
PLATFORM_KEYS = frozenset({"windows", "darwin", "linux"})
ActionPayload = list[str] | dict[str, str] | dict[str, list[str]] | str | None


class GridConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    cols: int = Field(default=4, ge=1, le=8)
    rows: int = Field(default=3, ge=1, le=6)


class ButtonConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1, max_length=64, pattern=r"^[a-zA-Z0-9_-]+$")
    label: str = Field(min_length=1, max_length=32)
    sublabel: str | None = Field(default=None, max_length=16)
    icon: str = Field(default="zap", min_length=1, max_length=40)
    color: str = Field(default="#38bdf8", pattern=r"^#[0-9a-fA-F]{6}$")
    layout: Literal["wide", "compact"] | None = None
    type: ActionType
    payload: ActionPayload = None
    hold_label: str | None = Field(default=None, max_length=24)
    hold_type: ActionType | None = None
    hold_payload: ActionPayload = None
    hold_only: bool = False

    def _validate_action_spec(
        self,
        action_type: ActionType,
        action_payload: ActionPayload,
        label_prefix: str = "",
    ) -> None:
        if action_type == "hotkey" and isinstance(action_payload, dict):
            self._validate_hotkey_os_map(action_payload, label_prefix)
        elif action_type in {"hotkey", "macro"} and not isinstance(action_payload, list):
            raise ValueError(
                f"Button '{self.id}' {label_prefix}type '{action_type}' requires a list payload"
                + (" or an OS map" if action_type == "hotkey" else "")
            )
        if action_type == "url":
            if not isinstance(action_payload, str) or not action_payload.strip():
                raise ValueError(
                    f"Button '{self.id}' {label_prefix}type 'url' requires a non-empty string"
                )
            parsed = urlparse(action_payload.strip())
            scheme = parsed.scheme.lower()
            if scheme not in ALLOWED_URL_SCHEMES:
                raise ValueError(
                    f"Button '{self.id}' uses disallowed URL scheme '{scheme or 'none'}'"
                )
            if scheme in {"http", "https"} and not parsed.netloc:
                raise ValueError(f"Button '{self.id}' requires a valid host in URL")
            if scheme == "ms-settings" and not parsed.path:
                raise ValueError(f"Button '{self.id}' requires a target in ms-settings URI")
        if action_type == "app" and not isinstance(action_payload, (str, dict)):
            raise ValueError(
                f"Button '{self.id}' {label_prefix}type 'app' requires a string or OS map"
            )
        if (
            action_type == "language"
            and action_payload is not None
            and not isinstance(action_payload, str)
        ):
            raise ValueError(
                f"Button '{self.id}' {label_prefix}type 'language' requires null or a language code"
            )

    def _validate_hotkey_os_map(
        self, payload: dict[str, str] | dict[str, list[str]], label_prefix: str
    ) -> None:
        prefix = f"Button '{self.id}' {label_prefix}type 'hotkey'"
        if not payload:
            raise ValueError(f"{prefix} OS map needs at least one of: windows, darwin, linux")
        unknown = sorted(set(payload) - PLATFORM_KEYS)
        if unknown:
            raise ValueError(
                f"{prefix} OS map has unknown key(s) {', '.join(unknown)};"
                " use windows, darwin or linux"
            )
        for os_key, keys in payload.items():
            if not isinstance(keys, list) or not keys:
                raise ValueError(f"{prefix} OS map entry '{os_key}' must be a non-empty key list")

    @model_validator(mode="after")
    def validate_payload_shape(self) -> "ButtonConfig":
        self._validate_action_spec(self.type, self.payload)
        if self.hold_type is not None:
            self._validate_action_spec(self.hold_type, self.hold_payload, "hold ")
        elif self.hold_payload is not None:
            raise ValueError(f"Button '{self.id}' defines hold_payload without hold_type")
        return self


class ProfileConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: str = Field(min_length=1, max_length=24)
    match_processes: list[str] = Field(default_factory=list)
    match_titles: list[str] = Field(default_factory=list)
    preferred_language: str | None = Field(default=None, pattern=r"^[a-zA-Z]{2}$")
    buttons: list[ButtonConfig] = Field(default_factory=list)


class DeckConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    grid: GridConfig = Field(default_factory=GridConfig)
    audio_bar: list[ButtonConfig] = Field(default_factory=list)
    buttons: list[ButtonConfig] = Field(default_factory=list)
    profiles: dict[str, ProfileConfig] = Field(default_factory=dict)

    def all_buttons(self) -> dict[str, ButtonConfig]:
        profile_buttons = [btn for profile in self.profiles.values() for btn in profile.buttons]
        return {btn.id: btn for btn in [*self.audio_bar, *self.buttons, *profile_buttons]}

    def resolve_profile_id(self, process_name: str, window_title: str) -> str:
        proc = _process_key(process_name)
        title = window_title.strip().lower()
        if not proc and not title:
            return "default"

        for profile_id, profile in self.profiles.items():
            proc_matches = any(_process_key(p) == proc for p in profile.match_processes if proc)
            title_matches = any(t.lower() in title for t in profile.match_titles if title)
            if proc_matches or title_matches:
                return profile_id
        return "default"

    @model_validator(mode="after")
    def validate_integrity(self) -> "DeckConfig":
        if "default" in self.profiles:
            raise ValueError("'default' is a reserved profile name; define default buttons at root")

        profile_buttons = [btn for profile in self.profiles.values() for btn in profile.buttons]
        combined = [*self.audio_bar, *self.buttons, *profile_buttons]
        seen: set[str] = set()
        for btn in combined:
            if btn.id in seen:
                raise ValueError(f"Duplicate button id detected: '{btn.id}'")
            seen.add(btn.id)

        registry = {btn.id: btn for btn in combined}

        def check_macro(macro_id: str, visiting: set[str]) -> None:
            if macro_id in visiting:
                raise ValueError(f"Cyclic macro dependency detected involving '{macro_id}'")
            target_btn = registry.get(macro_id)
            if target_btn is None:
                raise ValueError(f"Macro references unknown button id: '{macro_id}'")
            if target_btn.type == "macro" and isinstance(target_btn.payload, list):
                next_visiting = visiting | {macro_id}
                for child_id in target_btn.payload:
                    check_macro(child_id, next_visiting)

        for btn in combined:
            if btn.type == "macro" and isinstance(btn.payload, list):
                for target_id in btn.payload:
                    check_macro(target_id, {btn.id})

        return self
