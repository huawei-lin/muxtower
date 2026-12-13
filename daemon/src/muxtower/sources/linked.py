"""Linked servers: an agent in a pane that serves an API muxtower links to, one link per pane (`[server]` in its
runtime TOML). `LINKED_PROTOCOLS` is keyed by protocol, the value a TOML names in `server.protocol`, never by
runtime: what a protocol is (how muxtower talks to such a server) is here, what a runtime is stays in its TOML.

Shipped dark: no shipped runtime declares `[server]` yet, so nothing links until one does."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from muxtower.sources.opencode.ports import LinkedActions, ServerPort, Tracker


@dataclass(frozen=True)
class LinkedProtocol:
    key: str
    # the argument that names the address its server listens on: a runtime's `server.args` must give it as
    # 127.0.0.1 (loopback, IPv4: what `infra/listeners.py` finds), or its `[server]` is dropped at load
    host_flag: str
    # (port on 127.0.0.1, username, password) -> a client of one such server; the only network code
    client: Callable[[int, str, str], "ServerPort"]
    tracker: Callable[[], "Tracker"]  # what one server says of its pane, kept; one per link
    actions: Callable[[], "LinkedActions"]  # answers, abort, messages


def _opencode(port: int, username: str, password: str) -> "ServerPort":
    from muxtower.sources.opencode.client import OpenCodeClient

    return OpenCodeClient(port, username, password)


def _opencode_tracker() -> "Tracker":
    from muxtower.sources.opencode.state import OpenCodeTracker

    return OpenCodeTracker()


def _opencode_actions() -> "LinkedActions":
    from muxtower.sources.opencode.actions import OpenCodeActions

    return OpenCodeActions()


LOOPBACK = "127.0.0.1"


def pins_loopback(protocol: LinkedProtocol, args: list[str]) -> bool:
    """Whether `args` name 127.0.0.1, and only it, as where the server listens (`--hostname 127.0.0.1`, or
    `--hostname=127.0.0.1`)."""
    named = [args[i + 1] for i, a in enumerate(args[:-1]) if a == protocol.host_flag]
    named += [a.split("=", 1)[1] for a in args if a.startswith(f"{protocol.host_flag}=")]
    return bool(named) and all(host == LOOPBACK for host in named)


LINKED_PROTOCOLS: dict[str, LinkedProtocol] = {
    "opencode": LinkedProtocol("opencode", "--hostname", _opencode, _opencode_tracker, _opencode_actions)
}
