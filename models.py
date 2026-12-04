from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

ActionType = Literal["hotkey", "url", "app", "lock", "macro"]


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
        if self.type == "url" and (not isinstance(self.payload, str) or not self.payload.strip()):
            raise ValueError(f"Button '{self.id}' of type 'url' requires a non-empty string")
        if self.type == "app" and not isinstance(self.payload, (str, dict)):
            raise ValueError(f"Button '{self.id}' of type 'app' requires a string or OS map")
        return self


class DeckConfig(BaseModel):
    grid: GridConfig = Field(default_factory=GridConfig)
    audio_bar: list[ButtonConfig] = Field(default_factory=list)
    buttons: list[ButtonConfig] = Field(default_factory=list)

    def all_buttons(self) -> dict[str, ButtonConfig]:
        return {btn.id: btn for btn in [*self.audio_bar, *self.buttons]}

    @model_validator(mode="after")
    def validate_integrity(self) -> "DeckConfig":
        combined = [*self.audio_bar, *self.buttons]
        seen: set[str] = set()
        for btn in combined:
            if btn.id in seen:
                raise ValueError(f"Duplicate button id detected: '{btn.id}'")
            seen.add(btn.id)

        registry = {btn.id: btn for btn in combined}

        # Validate macro targets and detect cyclic dependencies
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


class ExecutionResult(BaseModel):
    status: Literal["ok"] = "ok"
    triggered: str
    audio: dict[str, Any] | None = None
    media: dict[str, Any] | None = None