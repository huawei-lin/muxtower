"""Listeners added and removed while uvicorn serves: LAN mode follows the network without a restart.

uvicorn binds its sockets once, at startup. `LanServer.add` does for one more socket what uvicorn's own startup
does for each (`loop.create_server` with its HTTP protocol), through attributes uvicorn has kept for years but
does not promise (`config.http_protocol_class`, `server_state`, `lifespan.state`, `config.backlog`). They are
checked once LAN mode is on (`check`); if one is missing, LAN mode is off with a warning and the daemon serves on.

These listeners are this module's own (`_bound`), never in uvicorn's `servers`: uvicorn's startup resets that
list after the lifespan starts. Nothing is added before uvicorn has started or once it is stopping. Its
`shutdown` closes them first, so a stop or an update does not wait out a phone that keeps reconnecting."""

import asyncio
import logging
import socket
from typing import Any

import uvicorn

from muxtower.lan.plan import bindable

logger = logging.getLogger("muxtower.lan")


class LiveUnavailable(Exception):
    """uvicorn's internals are not what this needs: LAN mode cannot follow the network."""


class LanServer(uvicorn.Server):
    def __init__(self, config: uvicorn.Config) -> None:
        super().__init__(config)
        self._bound: dict[str, tuple[asyncio.base_events.Server, int]] = {}
        self._closed = False

    @property
    def ready(self) -> bool:
        return self.started and not self.should_exit and not self._closed

    def check(self) -> None:
        """Raises LiveUnavailable unless what `add` uses is there. Call once `started`."""
        try:
            config: Any = self.config
            protocol = config.http_protocol_class
            backlog = config.backlog
            connections = self.server_state.connections
            state = self.lifespan.state
        except AttributeError as exc:
            raise LiveUnavailable(f"uvicorn has no {exc.name or 'attribute it needs'}") from exc
        if not callable(protocol) or not isinstance(backlog, int) or not isinstance(connections, set):
            raise LiveUnavailable("uvicorn's server is not as expected")
        if not isinstance(state, dict) or type(self).shutdown is uvicorn.Server.shutdown:
            raise LiveUnavailable("uvicorn's server is not as expected")

    def bound(self) -> set[str]:
        return set(self._bound)

    async def add(self, address: str, port: int) -> None:
        """Listen on `address` too. Raises OSError (the address is gone, the port taken there) or LiveUnavailable."""
        if not bindable(address):  # never a wildcard or anything but a private IPv4 address, whatever planned it
            raise LiveUnavailable(f"refused to listen on {address}")
        if not self.ready or address in self._bound:
            return
        config: Any = self.config
        loop = asyncio.get_running_loop()

        def protocol() -> asyncio.Protocol:
            made: asyncio.Protocol = config.http_protocol_class(
                config=config, server_state=self.server_state, app_state=self.lifespan.state, _loop=loop
            )
            return made

        sock = socket.create_server((address, port), family=socket.AF_INET, backlog=config.backlog)
        try:
            server = await loop.create_server(protocol, sock=sock, ssl=config.ssl, backlog=config.backlog)
        except BaseException:
            sock.close()
            raise
        if not self.ready:  # stopped while it bound
            server.close()
            return
        self._bound[address] = (server, port)

    def remove(self, address: str) -> None:
        """Stop listening on `address`, and end the connections that came in on it."""
        found = self._bound.pop(address, None)
        if found is None:
            return
        server, port = found
        server.close()
        for connection in list(self.server_state.connections):
            try:  # uvicorn's protocols keep their transport; one without is left to uvicorn
                transport: Any = connection.transport
                sockname = transport.get_extra_info("sockname") if transport is not None else None
            except AttributeError:
                continue
            if sockname and tuple(sockname[:2]) == (address, port):
                connection.shutdown()

    def close_all(self) -> None:
        """Idempotent: closes every LAN listener and adds none after."""
        self._closed = True
        for address in list(self._bound):
            server, _ = self._bound.pop(address)
            server.close()

    async def shutdown(self, sockets: list[socket.socket] | None = None) -> None:
        self.close_all()  # before uvicorn's graceful wait, which a reconnecting phone would otherwise fill
        await super().shutdown(sockets=sockets)
