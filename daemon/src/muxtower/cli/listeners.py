"""One server and lifespan for all addresses. Close every descriptor before an update execs."""

import logging
import socket
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager

from muxtower.lan import ALL_IPV4

log = logging.getLogger("muxtower")


@contextmanager
def listeners(host: str, port: int, extras: list[str], warnings: list[str]) -> Iterator[list[socket.socket]]:
    with ExitStack() as stack:
        sockets: list[socket.socket] = []

        def bind(address: str) -> None:
            # create_server sets SO_REUSEADDR on POSIX, IPv6-only and non-inheritable descriptors.
            family = socket.AF_INET6 if ":" in address else socket.AF_INET
            sock = socket.create_server((address, port), family=family, backlog=2048)
            sockets.append(stack.enter_context(sock))

        def optional(address: str) -> bool:
            try:
                bind(address)
            except OSError as exc:
                message = f"LAN address {address} is gone; run muxtower expose lan"
                log.error("%s (%s)", message, exc)
                warnings.append(message)
                return False
            return True

        # A wildcard owns the primary IPv4 port too. If it fails, the primary must still bind or fail loudly.
        wildcard = host == ALL_IPV4 or (ALL_IPV4 in extras and optional(ALL_IPV4))
        if host == ALL_IPV4 or not wildcard or ":" in host:
            bind(host)
        for ip in extras:
            if ip not in (host, ALL_IPV4) and (not wildcard or ":" in ip):
                optional(ip)
        yield sockets
