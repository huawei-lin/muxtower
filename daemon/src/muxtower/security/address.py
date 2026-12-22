"""The address a refused request is counted under: the client `net.ClientAddress` finds (X-Forwarded-For only
from a trusted proxy, an IP or `invalid`), where it is, and whether a proxy told it."""

import logging
from collections.abc import Callable

from starlette.requests import HTTPConnection

from muxtower.auth.request_source import SourceKind, classify
from muxtower.net import ClientAddress
from muxtower.security.models import INVALID_ADDRESS, AddressKind
from muxtower.security.tracker import Address
from muxtower.security.windows import address_key

logger = logging.getLogger("muxtower")

KINDS = {
    SourceKind.THIS_MACHINE: AddressKind.THIS_MACHINE,
    SourceKind.PRIVATE: AddressKind.PRIVATE,
    SourceKind.TAILNET: AddressKind.TAILNET,
    SourceKind.INTERNET: AddressKind.INTERNET,
}


def client_locator(addresses: ClientAddress) -> Callable[[HTTPConnection], Address]:
    def locate(conn: HTTPConnection) -> Address:
        """Pure, on the event loop: no command run (this machine's own addresses are not listed: only loopback
        says "this machine" here)."""
        client = addresses.of(conn)
        key = address_key(client)
        peer = addresses.peer(conn)
        if key == INVALID_ADDRESS:
            kind = AddressKind.INVALID
        else:
            kind = KINDS[classify(client, set())]
        return Address(key, kind, via_proxy=client != peer, unforwarded=addresses.unforwarded(conn))

    return locate


PROXIES_TOLD = 16  # peers named at most: a warning each, so nobody on the network can fill the log


class UntrustedProxies:
    """Says once per peer that a private address sends an X-Forwarded-For nobody believes: most likely the owner's
    reverse proxy, missing from `trusted_proxies`, so that all its clients count as one address."""

    def __init__(self, addresses: ClientAddress) -> None:
        self.addresses = addresses
        self._told: set[str] = set()  # on the event loop only

    def look(self, conn: HTTPConnection) -> None:
        if len(self._told) >= PROXIES_TOLD:
            return
        peer = self.addresses.untrusted_forwarder(conn)
        if peer is None or peer in self._told or classify(peer, set()) is SourceKind.INTERNET:
            return
        self._told.add(peer)
        logger.warning(
            "%s sends X-Forwarded-For but is not in trusted_proxies, so the header is ignored: if it is your reverse "
            "proxy, add it, or all its clients count as one address (docs/install.md)", peer,
        )  # fmt: skip
