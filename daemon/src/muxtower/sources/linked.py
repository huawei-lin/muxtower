"""Linked servers: an agent in a pane that serves an API muxtower links to, one link per pane (`[server]` in its
runtime TOML). `LINKED_PROTOCOLS` is keyed by protocol, the value a TOML names in `server.protocol`, never by
runtime: what a protocol is (how muxtower talks to such a server) is here, what a runtime is stays in its TOML.

Shipped dark: no shipped runtime declares `[server]` yet, so nothing links until one does."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from muxtower.sources.opencode.ports import ServerPort


@dataclass(frozen=True)
class LinkedProtocol:
    key: str
    # (port on 127.0.0.1, username, password) -> a client of one such server; the only network code
    client: Callable[[int, str, str], "ServerPort"]


def _opencode(port: int, username: str, password: str) -> "ServerPort":
    from muxtower.sources.opencode.client import OpenCodeClient

    return OpenCodeClient(port, username, password)


LINKED_PROTOCOLS: dict[str, LinkedProtocol] = {"opencode": LinkedProtocol("opencode", _opencode)}
