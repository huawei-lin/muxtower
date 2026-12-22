from typing import Protocol

from muxtower.connection.models import TurnOffError
from muxtower.connection.serve_config import TailnetState, Version


class TailscaleUnread(Exception):
    """Tailscale's state is not known. Its text is one of a few fixed ones, safe to log."""


class TailscalePort(Protocol):
    """This machine's Tailscale. Every call blocks."""

    def state(self, port: int) -> TailnetState:
        """What it serves to the daemon's `port`. Raises TailscaleUnread."""
        ...

    def cli_version(self) -> Version | None: ...

    def serve(self, https: int, proxy: str) -> TurnOffError | None:
        """Serve `proxy` at `https` on the tailnet only. What went wrong is a guess: read `state` again."""
        ...
