"""The address a refused request is counted under: the client `net.ClientAddress` finds (X-Forwarded-For only
from a trusted proxy, an IP or `invalid`), where it is, and whether a proxy told it."""

from collections.abc import Callable

from starlette.requests import HTTPConnection

from muxtower.auth.request_source import SourceKind, classify
from muxtower.net import ClientAddress
from muxtower.security.models import INVALID_ADDRESS, AddressKind
from muxtower.security.tracker import Address
from muxtower.security.windows import address_key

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
