"""Ports for running out-of-band side chat prompts and persisting thread messages."""

from pathlib import Path
from typing import Protocol

from muxtower.agents.account_models import AccountBinding
from muxtower.runtimes.spec import RuntimeConfig
from muxtower.side_chat.models import SideChatMessage


class SideChatRunner(Protocol):
    def ask(
        self,
        runtime: RuntimeConfig,
        instructions: str,
        payload: str,
        *,
        account: AccountBinding | None = None,
        cwd: Path | None = None,
        agent_id: str | None = None,
    ) -> str: ...


class SideChatStore(Protocol):
    def list(self, session_id: str) -> list[SideChatMessage]: ...

    def append(self, session_id: str, message: SideChatMessage) -> None: ...

    def clear(self, session_id: str) -> None: ...
