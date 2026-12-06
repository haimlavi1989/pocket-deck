import asyncio
from collections.abc import Awaitable, Callable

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

    async def execute(self, button_id: str, config: DeckConfig) -> ExecutionResult:
        if button_id in self._builtins:
            return await self._builtins[button_id]()

        buttons: dict[str, ButtonConfig] = config.all_buttons()
        btn = buttons.get(button_id)
        if btn is None:
            raise UnknownButtonError(f"Unknown button_id: {button_id}")

        if btn.type == "language" and self._language is not None:
            if isinstance(btn.payload, str) and btn.payload.lower() not in {"", "next", "cycle"}:
                lang_state = await asyncio.to_thread(self._language.set_language, btn.payload)
            else:
                lang_state = await asyncio.to_thread(self._language.cycle_language)
            return ExecutionResult(triggered=button_id, language=lang_state)

        await asyncio.to_thread(execute_action, btn.type, btn.payload, buttons)
        return ExecutionResult(triggered=button_id)
