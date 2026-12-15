"""One server and lifespan for all addresses. Close every descriptor before an update execs."""

import errno
import logging
import socket
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager

from muxtower.lan import ALL_IPV4

log = logging.getLogger("muxtower")


def _warning(address: str, port: int, exc: OSError) -> str:
    if exc.errno == errno.EADDRNOTAVAIL:
        return (
            f"LAN address {address} was not available at start: restart muxtower once the network is up, "
            "or run muxtower expose lan if it changed"
        )
    if exc.errno == errno.EADDRINUSE:
        return f"Port {port} is in use by another program on {address}."
    return f"Cannot listen on LAN address {address}: {exc.strerror or exc}"


@contextmanager
def listeners(host: str, port: int, extras: list[str], warnings: list[str]) -> Iterator[list[socket.socket]]:
    with ExitStack() as stack:
        sockets: list[socket.socket] = []

        def listen(address: str) -> socket.socket:
            # create_server sets SO_REUSEADDR on POSIX, IPv6-only and non-inheritable descriptors.
            family = socket.AF_INET6 if ":" in address else socket.AF_INET
            return socket.create_server((address, port), family=family, backlog=2048)

        def bind(address: str) -> None:
            sockets.append(stack.enter_context(listen(address)))

        def optional(address: str) -> bool:
            try:
                bind(address)
            except OSError as exc:
                message = _warning(address, port, exc)
                log.error("%s", message)
                warnings.append(message)
                return False
            return True

        # With SO_REUSEADDR macOS can accept a wildcard alongside another process on the primary.
        # Check the exact address first, then release it for systems where those binds conflict.
        if ALL_IPV4 in extras and host != ALL_IPV4 and ":" not in host:
            listen(host).close()
        wildcard = host == ALL_IPV4 or (ALL_IPV4 in extras and optional(ALL_IPV4))
        if host == ALL_IPV4 or not wildcard or ":" in host:
            bind(host)
        for ip in extras:
            if ip not in (host, ALL_IPV4) and (not wildcard or ":" in ip):
                optional(ip)
        yield sockets
