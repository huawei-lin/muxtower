"""A session source whose sessions' token usage is read elsewhere (a node's: its own daemon reads it)."""

from typing import Protocol, runtime_checkable

from muxtower.tokens.models import SessionUsage


@runtime_checkable
class TokenUsageSource(Protocol):
    def session_usage(self, session_id: str, zone: str | None) -> SessionUsage:
        """Blocking. NotFound when it reads none for that session."""
        ...
