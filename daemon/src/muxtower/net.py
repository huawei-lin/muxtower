"""The real client address behind trusted reverse proxies."""

import ipaddress

from starlette.requests import HTTPConnection

INVALID = "invalid"  # a forwarded address that is no IP: never the text itself (a proxy may pass anything)
NO_PEER = "unknown"  # no peer address at all (a Unix socket)


def normal(address: str) -> str:
    """An address as every user of it gets it: the IP (an IPv4-mapped one as IPv4), or `invalid`."""
    try:
        ip = ipaddress.ip_address(address.strip())
    except ValueError:
        return INVALID
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return str(ip.ipv4_mapped)
    return str(ip)


class ClientAddress:
    def __init__(self, trusted_proxies: list[str]) -> None:
        self.trusted = [ipaddress.ip_network(cidr, strict=False) for cidr in trusted_proxies]

    def _is_trusted(self, address: str) -> bool:
        try:
            ip = ipaddress.ip_address(address.strip())
        except ValueError:
            return False
        return any(ip in network for network in self.trusted)

    def peer(self, conn: HTTPConnection) -> str:
        """The connection's own peer, normalised (`normal`)."""
        return normal(conn.client.host) if conn.client else NO_PEER

    def of(self, conn: HTTPConnection) -> str:
        """Walk X-Forwarded-For from the right, skipping trusted proxies; the first other hop is the
        client. Without a trusted peer the header is ignored (anyone could have written it). Always an IP,
        `invalid` (a hop that is none, whatever it says) or `unknown` (no peer): what limiters key on, pairing
        requests show and incidents count."""
        peer = self.peer(conn)
        if not self._is_trusted(peer):
            return peer
        hops = [h.strip() for h in conn.headers.get("x-forwarded-for", "").split(",") if h.strip()]
        for hop in reversed(hops):
            if not self._is_trusted(hop):
                return normal(hop)
        return peer

    def unforwarded(self, conn: HTTPConnection) -> bool:
        """The peer is a trusted proxy that sent no X-Forwarded-For: the client is then the proxy's own address (or
        a process on this machine calling directly: the two cannot be told apart)."""
        return self._is_trusted(self.peer(conn)) and not conn.headers.get("x-forwarded-for", "").strip()
