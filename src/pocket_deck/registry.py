import asyncio
from collections.abc import Awaitable, Callable
from typing import Literal

from pocket_deck.actions import execute_action
from pocket_deck.backends.protocols import LanguageBackend
from pocket_deck.models import ButtonConfig, DeckConfig
from pocket_deck.state import ExecutionResult

BuiltinHandler = Callable[[], Awaitable[ExecutionResult]]


class UnknownButtonError(LookupError):
    """Raised when a trigger references a button_id not present in the active config."""


class CommandRegistry:
    """Dispatches built-in hardware commands and config-backed button actions."""

    def __init__(self, language_ctrl: LanguageBackend | None = None) -> None:
        self._builtins: dict[str, BuiltinHandler] = {}
        self._language = language_ctrl

    def register(self, command_id: str) -> Callable[[BuiltinHandler], BuiltinHandler]:
        def decorator(func: BuiltinHandler) -> BuiltinHandler:
            self._builtins[command_id] = func
            return func

        return decorator

    async def execute(
        self,
        button_id: str,
        config: DeckConfig,
        mode: Literal["tap", "hold"] = "tap",
    ) -> ExecutionResult:
        if button_id in self._builtins:
            return await self._builtins[button_id]()

        buttons: dict[str, ButtonConfig] = config.all_buttons()
        btn = buttons.get(button_id)
        if btn is None:
            raise UnknownButtonError(f"Unknown button_id: {button_id}")

        if mode == "tap" and btn.hold_only:
            return ExecutionResult(triggered=button_id)

        action_type = btn.hold_type if (mode == "hold" and btn.hold_type is not None) else btn.type
        action_payload = (
            btn.hold_payload if (mode == "hold" and btn.hold_type is not None) else btn.payload
        )

        if action_type == "language" and self._language is not None:
            if isinstance(action_payload, str) and action_payload.lower() not in {
                "",
                "next",
                "cycle",
            }:
                lang_state = await asyncio.to_thread(self._language.set_language, action_payload)
            else:
                lang_state = await asyncio.to_thread(self._language.cycle_language)
            return ExecutionResult(triggered=button_id, language=lang_state)

        await asyncio.to_thread(execute_action, action_type, action_payload, buttons)
        return ExecutionResult(triggered=button_id)
