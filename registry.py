import asyncio
from collections.abc import Awaitable, Callable

from actions import execute_action
from models import ButtonConfig, DeckConfig, ExecutionResult

BuiltinHandler = Callable[[], Awaitable[ExecutionResult]]


class CommandRegistry:
    """Dispatches built-in hardware commands and config-backed button actions."""

    def __init__(self) -> None:
        self._builtins: dict[str, BuiltinHandler] = {}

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
            raise KeyError(f"Unknown button_id: {button_id}")

        await asyncio.to_thread(execute_action, btn.type, btn.payload, buttons)
        return ExecutionResult(triggered=button_id)