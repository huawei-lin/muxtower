"""One request's path, from the socket it came in on and which headers it carried. Pure."""

from dataclasses import dataclass

from muxtower.auth.request_source import SourceKind
from muxtower.auth.request_source import classify as source_of
from muxtower.connection.models import Listener, PathKind, Reach
from muxtower.connection.registry import HINTS
from muxtower.net import INVALID, NO_PEER, normal

EVERY_INTERFACE = frozenset({"0.0.0.0", "::", "[::]"})  # noqa: S104 - compared with, never bound


@dataclass(frozen=True)
class Arrival:
    """A request as it came in."""

    peer: str  # `ClientAddress.peer`
    client: str  # `ClientAddress.of`, shown
    local: str | None  # the address its socket reached
    headers: frozenset[str]  # names only, lower case


@dataclass(frozen=True)
class Seen:
    kind: PathKind
    reach: Reach
    reported: bool


def listener_of(local: str | None, lan: bool, host: str, extra_hosts: list[str]) -> Listener:
    """`lan`: LAN mode holds that address. An accepted socket names the address it reached, never the wildcard it
    was bound to, so a wildcard in the settings covers whatever is not LAN mode's."""
    if lan:
        return Listener.LAN
    if EVERY_INTERFACE & {host, *extra_hosts}:
        return Listener.EVERY_INTERFACE
    return Listener.FIXED if local is not None and normal(local) in extra_hosts else Listener.PRIMARY


def classify(arrival: Arrival, listener: Listener) -> Seen:
    for hint in HINTS:
        if hint.headers & arrival.headers:
            return Seen(hint.kind, hint.reach, reported=True)
    if arrival.peer in (NO_PEER, INVALID):  # a Unix socket: whatever holds its other end
        return Seen(PathKind.PROXY, Reach.UNKNOWN, reported=False)
    source = source_of(arrival.peer, own=set())
    if source is SourceKind.THIS_MACHINE:
        return Seen(PathKind.LOOPBACK, Reach.LOCAL, reported=False)
    kind = PathKind.LAN if listener is Listener.LAN else PathKind.DIRECT
    return Seen(kind, Reach.PUBLIC if source is SourceKind.INTERNET else Reach.NETWORK, reported=False)
