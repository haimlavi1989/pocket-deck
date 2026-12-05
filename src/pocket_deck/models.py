from typing import Literal
from urllib.parse import urlparse

from pydantic import BaseModel, Field, model_validator

ActionType = Literal["hotkey", "url", "app", "lock", "macro", "language"]
MediaStatus = Literal[
    "idle",
    "closed",
    "opened",
    "changing",
    "stopped",
    "playing",
    "paused",
    "unavailable",
]
ContextMode = Literal["auto", "manual"]
ALLOWED_URL_SCHEMES = frozenset({"http", "https", "ms-settings"})


class GridConfig(BaseModel):
    cols: int = Field(default=4, ge=1, le=8)
    rows: int = Field(default=3, ge=1, le=6)


class ButtonConfig(BaseModel):
    id: str = Field(min_length=1, max_length=64, pattern=r"^[a-zA-Z0-9_-]+$")
    label: str = Field(min_length=1, max_length=32)
    sublabel: str | None = Field(default=None, max_length=16)
    icon: str = Field(default="zap", min_length=1, max_length=40)
    color: str = Field(default="#38bdf8", pattern=r"^#[0-9a-fA-F]{6}$")
    type: ActionType
    payload: list[str] | dict[str, str] | str | None = None

    @model_validator(mode="after")
    def validate_payload_shape(self) -> "ButtonConfig":
        if self.type in {"hotkey", "macro"} and not isinstance(self.payload, list):
            raise ValueError(f"Button '{self.id}' of type '{self.type}' requires a list payload")
        if self.type == "url":
            if not isinstance(self.payload, str) or not self.payload.strip():
                raise ValueError(f"Button '{self.id}' of type 'url' requires a non-empty string")
            parsed = urlparse(self.payload.strip())
            scheme = parsed.scheme.lower()
            if scheme not in ALLOWED_URL_SCHEMES:
                raise ValueError(
                    f"Button '{self.id}' uses disallowed URL scheme '{scheme or 'none'}'"
                )
            if scheme in {"http", "https"} and not parsed.netloc:
                raise ValueError(f"Button '{self.id}' requires a valid host in URL")
            if scheme == "ms-settings" and not parsed.path:
                raise ValueError(f"Button '{self.id}' requires a target in ms-settings URI")
        if self.type == "app" and not isinstance(self.payload, (str, dict)):
            raise ValueError(f"Button '{self.id}' of type 'app' requires a string or OS map")
        if (
            self.type == "language"
            and self.payload is not None
            and not isinstance(self.payload, str)
        ):
            raise ValueError(
                f"Button '{self.id}' of type 'language' requires null or a language code"
            )
        return self


class ProfileConfig(BaseModel):
    label: str = Field(min_length=1, max_length=24)
    match_processes: list[str] = Field(default_factory=list)
    match_titles: list[str] = Field(default_factory=list)
    preferred_language: str | None = Field(default=None, pattern=r"^[a-zA-Z]{2}$")
    buttons: list[ButtonConfig] = Field(default_factory=list)


class DeckConfig(BaseModel):
    grid: GridConfig = Field(default_factory=GridConfig)
    audio_bar: list[ButtonConfig] = Field(default_factory=list)
    buttons: list[ButtonConfig] = Field(default_factory=list)
    profiles: dict[str, ProfileConfig] = Field(default_factory=dict)

    def all_buttons(self) -> dict[str, ButtonConfig]:
        profile_buttons = [btn for profile in self.profiles.values() for btn in profile.buttons]
        return {btn.id: btn for btn in [*self.audio_bar, *self.buttons, *profile_buttons]}

    def resolve_profile_id(self, process_name: str, window_title: str) -> str:
        proc = process_name.strip().lower()
        title = window_title.strip().lower()
        if not proc and not title:
            return "default"

        for profile_id, profile in self.profiles.items():
            proc_matches = any(p.lower() == proc for p in profile.match_processes if proc)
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


class AudioState(BaseModel):
    supported: bool = True
    volume: int = Field(default=0, ge=0, le=100)
    muted: bool = False
    mic_muted: bool = False
    output_device: str = ""
    output_devices: list[str] = Field(default_factory=list)


class MediaState(BaseModel):
    supported: bool = True
    is_playing: bool = False
    status: MediaStatus = "idle"
    title: str = ""
    has_session: bool = False


class LanguageState(BaseModel):
    supported: bool = True
    current: str = ""
    layouts: list[str] = Field(default_factory=list)


class TelemetryState(BaseModel):
    cpu_percent: int = Field(default=0, ge=0, le=100)
    ram_percent: int = Field(default=0, ge=0, le=100)


class ForegroundApp(BaseModel):
    process: str = ""
    title: str = ""


class ContextState(BaseModel):
    process: str = ""
    title: str = ""
    active_profile: str = "default"
    mode: ContextMode = "auto"
    auto_supported: bool = True


class SystemState(BaseModel):
    version: str
    audio: AudioState = Field(default_factory=AudioState)
    media: MediaState = Field(default_factory=MediaState)
    language: LanguageState = Field(default_factory=LanguageState)
    telemetry: TelemetryState = Field(default_factory=TelemetryState)
    context: ContextState = Field(default_factory=ContextState)


class StateEnvelope(BaseModel):
    type: Literal["state"] = "state"
    data: SystemState


class AudioResponse(BaseModel):
    status: Literal["ok"] = "ok"
    audio: AudioState


class LanguageResponse(BaseModel):
    status: Literal["ok"] = "ok"
    language: LanguageState


class ContextResponse(BaseModel):
    status: Literal["ok"] = "ok"
    context: ContextState


class ExecutionResult(BaseModel):
    status: Literal["ok"] = "ok"
    triggered: str
    audio: AudioState | None = None
    media: MediaState | None = None
    language: LanguageState | None = None
