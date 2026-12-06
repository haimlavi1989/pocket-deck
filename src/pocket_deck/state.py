from typing import Literal

from pydantic import BaseModel, Field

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
    supported: bool = True
    process: str = ""
    title: str = ""
    active_profile: str = "default"
    mode: ContextMode = "auto"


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
