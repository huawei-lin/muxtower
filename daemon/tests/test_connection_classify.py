"""A request's path from its socket and its headers' names: the table the classifier reads, and what a socket says
when no header does. Made-up addresses only."""

import ipaddress

import pytest

from muxtower.connection import words
from muxtower.connection.classify import EVERY_INTERFACE, Arrival, classify, listener_of
from muxtower.connection.models import Listener, PathKind, Reach
from muxtower.connection.registry import HINTS

EXPECTED = {
    "cf-connecting-ip": (PathKind.CLOUDFLARE, Reach.PUBLIC),
    "cf-ray": (PathKind.CLOUDFLARE, Reach.PUBLIC),
    "tailscale-funnel-request": (PathKind.FUNNEL, Reach.PUBLIC),
    "tailscale-user-login": (PathKind.TAILSCALE, Reach.UNKNOWN),
    "tailscale-user-name": (PathKind.TAILSCALE, Reach.UNKNOWN),
    "tailscale-user-profile-pic": (PathKind.TAILSCALE, Reach.UNKNOWN),
    "tailscale-headers-info": (PathKind.TAILSCALE, Reach.UNKNOWN),
    "x-forwarded-for": (PathKind.PROXY, Reach.UNKNOWN),
    "x-forwarded-host": (PathKind.PROXY, Reach.UNKNOWN),
    "x-forwarded-proto": (PathKind.PROXY, Reach.UNKNOWN),
    "forwarded": (PathKind.PROXY, Reach.UNKNOWN),
    "x-real-ip": (PathKind.PROXY, Reach.UNKNOWN),
}


def arrival(peer: str, *headers: str) -> Arrival:
    return Arrival(peer=peer, client=peer, local="127.0.0.1", headers=frozenset({"host", "authorization", *headers}))


def test_every_header_of_the_table_is_expected_here() -> None:
    assert {h for hint in HINTS for h in hint.headers} == set(EXPECTED)
    assert all(h == h.lower() for h in EXPECTED)


@pytest.mark.parametrize("header", sorted(EXPECTED))
@pytest.mark.parametrize("peer", ["127.0.0.1", "192.168.1.30", "203.0.113.7"])
def test_a_header_gives_its_kind_whoever_sent_it_and_only_as_reported(header: str, peer: str) -> None:
    seen = classify(arrival(peer, header), Listener.PRIMARY)
    assert (seen.kind, seen.reach) == EXPECTED[header] and seen.reported


def test_the_more_public_kind_wins() -> None:
    assert classify(arrival("127.0.0.1", *EXPECTED), Listener.PRIMARY).kind is PathKind.CLOUDFLARE
    rest = [h for h in EXPECTED if not h.startswith("cf-")]
    assert classify(arrival("127.0.0.1", *rest), Listener.PRIMARY).kind is PathKind.FUNNEL
    # A sign-in gate's header softens nothing.
    gated = classify(arrival("127.0.0.1", "cf-ray", "cf-access-jwt-assertion"), Listener.PRIMARY)
    assert gated.reach is Reach.PUBLIC


@pytest.mark.parametrize(
    ("peer", "listener", "kind", "reach"),
    [
        ("127.0.0.1", Listener.PRIMARY, PathKind.LOOPBACK, Reach.LOCAL),
        ("::1", Listener.PRIMARY, PathKind.LOOPBACK, Reach.LOCAL),
        ("192.168.1.30", Listener.LAN, PathKind.LAN, Reach.NETWORK),
        ("192.168.1.30", Listener.FIXED, PathKind.DIRECT, Reach.NETWORK),
        ("100.64.0.11", Listener.EVERY_INTERFACE, PathKind.DIRECT, Reach.NETWORK),
        ("203.0.113.7", Listener.EVERY_INTERFACE, PathKind.DIRECT, Reach.PUBLIC),
        ("unknown", Listener.PRIMARY, PathKind.PROXY, Reach.UNKNOWN),
        ("invalid", Listener.PRIMARY, PathKind.PROXY, Reach.UNKNOWN),
    ],
)
def test_without_a_header_the_socket_says(peer: str, listener: Listener, kind: PathKind, reach: Reach) -> None:
    seen = classify(arrival(peer), listener)
    assert (seen.kind, seen.reach, seen.reported) == (kind, reach, False)


def test_listeners() -> None:
    assert {str(ipaddress.ip_address(h.strip("[]"))) for h in EVERY_INTERFACE} == {"0.0.0.0", "::"}  # noqa: S104
    fixed = ["192.168.1.20"]
    assert listener_of("192.168.1.20", True, "127.0.0.1", []) is Listener.LAN
    assert listener_of("192.168.1.20", False, "127.0.0.1", fixed) is Listener.FIXED
    assert listener_of("127.0.0.1", False, "127.0.0.1", fixed) is Listener.PRIMARY
    assert listener_of(None, False, "127.0.0.1", fixed) is Listener.PRIMARY
    for host in sorted(EVERY_INTERFACE):
        assert listener_of("192.168.1.20", False, host, []) is Listener.EVERY_INTERFACE
        assert listener_of("192.168.1.20", False, "127.0.0.1", [host]) is Listener.EVERY_INTERFACE


def test_a_direct_public_path_says_which_setting_opened_it() -> None:
    seen = classify(arrival("203.0.113.7"), Listener.EVERY_INTERFACE)
    by_extra = words.steps(seen, Listener.EVERY_INTERFACE, "127.0.0.1", [])
    assert by_extra[0].command == "muxtower expose lan --off"
    for host in sorted(EVERY_INTERFACE):
        assert words.steps(seen, Listener.EVERY_INTERFACE, host, [])[0].command == 'host = "127.0.0.1"'


def test_cloudflare_never_sounds_like_something_muxtower_closes() -> None:
    seen = classify(arrival("127.0.0.1", "cf-ray"), Listener.PRIMARY)
    assert "cannot close" in words.detail(seen) and "sign-in gate" in words.detail(seen)
    steps = words.steps(seen, Listener.PRIMARY, "127.0.0.1", [])
    assert steps and all(s.command is None for s in steps)
