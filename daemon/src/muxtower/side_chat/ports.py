"""The machine-local side chat ports."""

from pathlib import Path
from typing import Protocol

from muxtower.runtimes.spec import RuntimeConfig
from muxtower.side_chat.models import SideChatMessage


class SideChatRunner(Protocol):
    def ask(
        self, runtime: RuntimeConfig, home: Path | None, parent: str | None, payload: str, folder: str | None = None
    ) -> str: ...


class SideChatStore(Protocol):
    def list(self, session_id: str, thread: str) -> list[SideChatMessage]: ...
    def append(self, session_id: str, thread: str, pair: tuple[SideChatMessage, SideChatMessage]) -> None: ...
    def clear(self, session_id: str) -> None: ...
