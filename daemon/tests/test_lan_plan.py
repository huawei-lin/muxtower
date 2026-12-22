"""Which addresses LAN mode serves, from a made-up scan and config, and how the config file is read."""

import logging
from ipaddress import IPv4Address, IPv4Interface
from pathlib import Path

import pytest

from muxtower.lan.config import ConfigUnreadable, LanConfig, Mode, parse, read, signature
from muxtower.lan.networks import Network, parse_network
from muxtower.lan.plan import ROUTER_CHANGED, WILDCARD_NOTE, bindable, plan
from muxtower.lan.scan import Interface, Scan

HOME_MAC = "02:00:5e:00:53:01"
PLACE = "192.168.77.0/24 via 192.168.77.1"  # its router's MAC address could not be read
HOME = f"{PLACE} at {HOME_MAC}"


def home(mac: str | None = HOME_MAC, address: str = "192.168.77.20", name: str = "eth0") -> Interface:
    return Interface(name, True, (IPv4Interface(f"{address}/24"),), IPv4Address("192.168.77.1"), mac)


def office() -> Interface:
    return Interface("wlan0", True, (IPv4Interface("10.20.30.40/24"),), IPv4Address("10.20.30.1"), "02:00:5e:00:53:02")


def cable() -> Interface:
    return Interface("eth1", True, (IPv4Interface("10.9.0.2/24"),), None, None)


def approved(*networks: str, mode: Mode = Mode.APPROVED, extra: tuple[str, ...] = ()) -> LanConfig:
    found = tuple(n for n in (parse_network(text) for text in networks) if n)
    return LanConfig(mode, found, None, extra)


def test_off_serves_nothing() -> None:
    assert plan(Scan((home(),)), LanConfig(), {"127.0.0.1"}, set()).open == {}


def test_approved_serves_only_the_approved_network_per_interface() -> None:
    result = plan(Scan((home(), office())), approved(HOME), {"127.0.0.1"}, set())
    assert list(result.open) == ["192.168.77.20"]
    assert [p.address for p in result.unapproved] == ["10.20.30.40"]


def test_private_mode_serves_every_private_network_but_never_the_rest() -> None:
    odd = (
        Interface("docker0", True, (IPv4Interface("172.17.0.1/16"),)),  # virtual
        Interface("ppp0", False, (IPv4Interface("10.64.0.9/32"),)),  # not Ethernet
        Interface("utun3", True, (IPv4Interface("10.66.0.3/32"),)),  # a tunnel by name
    )
    result = plan(Scan((home(), office(), cable(), *odd)), approved(mode=Mode.PRIVATE), {"127.0.0.1"}, set())
    assert sorted(result.open) == ["10.20.30.40", "10.9.0.2", "192.168.77.20"]
    assert all(bindable(address) for address in result.open)


def test_a_different_router_mac_closes_and_says_so() -> None:
    result = plan(Scan((home(mac="02:00:5e:00:53:99"),)), approved(HOME), set(), {"192.168.77.20"})
    assert result.open == {}
    assert result.notes == [ROUTER_CHANGED.format(network="192.168.77.0/24 via 192.168.77.1")]


def test_an_unknown_router_mac_opens_nothing_but_keeps_what_stayed_bound() -> None:
    unknown = Scan((home(mac=None),))
    assert plan(unknown, approved(HOME), set(), set()).open == {}
    kept = plan(unknown, approved(HOME), set(), {"192.168.77.20"})
    assert list(kept.open) == ["192.168.77.20"]
    assert [p.address for p in kept.unidentified] == ["192.168.77.20"]


def test_a_router_that_was_asked_for_long_enough_is_served_until_another_one_shows() -> None:
    waited = {"192.168.77.20"}
    unknown = plan(Scan((home(mac=None),)), approved(HOME), set(), set(), waited)
    assert list(unknown.open) == ["192.168.77.20"] and unknown.confirmed == set()
    other = plan(Scan((home(mac="02:00:5e:00:53:99"),)), approved(HOME), set(), waited, waited)
    assert other.open == {} and other.refuted == waited


@pytest.mark.parametrize("mac", [None, HOME_MAC, "02:00:5e:00:53:99"])
def test_an_approval_without_a_mac_takes_any_router_there(mac: str | None) -> None:
    result = plan(Scan((home(mac=mac), office())), approved(PLACE), set(), set())
    assert list(result.open) == ["192.168.77.20"] and result.confirmed == {"192.168.77.20"}
    assert [p.address for p in result.unapproved] == ["10.20.30.40"]  # another subnet and router


RANGE = "192.168.77.0/24 via any"


@pytest.mark.parametrize(
    "here",
    [
        home(),
        home(mac="02:00:5e:00:53:99"),
        home(mac=None),
        Interface("eth0", True, (IPv4Interface("192.168.77.20/24"),), IPv4Address("192.168.77.254"), None),
        Interface("eth0", True, (IPv4Interface("192.168.77.20/24"),), None, None),
    ],
)
def test_an_approved_range_takes_any_router_or_none(here: Interface) -> None:
    result = plan(Scan((here,)), approved(HOME, RANGE), set(), set())
    assert list(result.open) == ["192.168.77.20"]
    assert (result.confirmed, result.unidentified, result.notes) == (set(), [], [])


def test_a_range_is_that_range_on_a_real_interface_only() -> None:
    for prefix in (23, 25):
        other = Interface("eth0", True, (IPv4Interface(f"192.168.77.20/{prefix}"),), IPv4Address("192.168.77.1"), None)
        assert plan(Scan((other,)), approved(RANGE), set(), set()).open == {}
    tunnel = Interface("utun3", True, (IPv4Interface("192.168.77.20/24"),))
    assert plan(Scan((tunnel,)), approved(RANGE), set(), set()).open == {}
    assert plan(Scan((home(),)), approved(RANGE, mode=Mode.PRIVATE), set(), set()).open.keys() == {"192.168.77.20"}
    no_router = Network(IPv4Interface("192.168.77.20/24").network, None)
    assert parse_network(RANGE) != no_router and str(parse_network(RANGE)) == RANGE


def test_another_router_address_is_another_network() -> None:
    moved = Interface("eth0", True, (IPv4Interface("192.168.77.20/24"),), IPv4Address("192.168.77.254"), None)
    assert plan(Scan((moved,)), approved(PLACE, HOME), set(), set(), {"192.168.77.20"}).open == {}


def test_a_router_outside_an_address_s_network_is_none_of_it() -> None:
    both = (IPv4Interface("192.168.77.20/24"), IPv4Interface("10.20.30.40/24"))
    here = Interface("eth0", True, both, IPv4Address("192.168.77.1"), HOME_MAC)
    assert [str(network) for _, network in here.networks()] == [HOME, "10.20.30.0/24 via none"]


def test_a_network_without_a_router_needs_its_own_approval() -> None:
    assert plan(Scan((cable(),)), approved(HOME), set(), set()).open == {}
    assert list(plan(Scan((cable(),)), approved("10.9.0.0/24 via none"), set(), set()).open) == ["10.9.0.2"]
    # No router seen: a VPN can hide it, so this is as one whose MAC address cannot be read.
    no_route = Interface("eth0", True, (IPv4Interface("192.168.77.20/24"),), None, None)
    for entry in (HOME, PLACE):
        assert plan(Scan((no_route,)), approved(entry), set(), set()).open == {}
        assert list(plan(Scan((no_route,)), approved(entry), set(), {"192.168.77.20"}).open) == ["192.168.77.20"]
        assert list(plan(Scan((no_route,)), approved(entry), set(), set(), {"192.168.77.20"}).open)
    assert plan(Scan((home(),)), approved("192.168.77.0/24 via none"), set(), set()).open == {}  # it has a router


def test_what_the_primary_or_a_fixed_listener_holds_is_not_bound_twice() -> None:
    result = plan(Scan((home(), office())), approved(mode=Mode.PRIVATE), {"127.0.0.1", "10.20.30.40"}, set())
    assert list(result.open) == ["192.168.77.20"]
    unknown = plan(Scan((home(mac=None), office())), approved(HOME), {"192.168.77.20", "10.20.30.40"}, set())
    assert (unknown.open, unknown.unidentified, unknown.unapproved) == ({}, [], [])  # nothing to open or explain
    stored = approved(HOME, extra=("0.0.0.0",))  # noqa: S104
    wildcard = plan(Scan((home(),)), stored, {"127.0.0.1", "0.0.0.0"}, set())  # noqa: S104
    assert wildcard.open == {} and wildcard.notes == [WILDCARD_NOTE]


def test_bindable_is_rfc1918_ipv4_only() -> None:
    for good in ("10.1.2.3", "172.16.0.1", "192.168.77.20"):
        assert bindable(good)
    for bad in ("0.0.0.0", "127.0.0.1", "169.254.1.1", "100.64.1.2", "203.0.113.5", "fd00::1", "::", "x"):  # noqa: S104
        assert not bindable(bad), bad


def test_config_keys_and_bad_entries(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.ERROR, "muxtower.lan")
    config = parse(
        {
            "lan": "approved",
            "lan_networks": [HOME, PLACE, f"{PLACE} at nonsense", f"{PLACE} at", "nonsense", HOME],
            "lan_name": "Build-Box.local.",
            "extra_hosts": ["10.20.30.40", "0.0.0.0", "203.0.113.5"],  # noqa: S104
        }
    )
    assert config.mode is Mode.APPROVED and [str(n) for n in config.networks] == [HOME, PLACE]
    assert config.name == "build-box.local"
    assert config.extra_hosts == ("10.20.30.40", "0.0.0.0") and config.wildcard  # noqa: S104
    assert caplog.text.count("ignoring lan_networks entry") == 3
    assert parse({"lan": "everywhere"}).mode is None
    assert parse({"lan_networks": "x", "lan_name": "not a name!"}) == LanConfig()


def test_the_file_is_the_only_source(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MUXTOWER_LAN", "private")
    monkeypatch.setenv("MUXTOWER_LAN_NETWORKS", HOME)
    file = tmp_path / "config.toml"
    assert read(file) == LanConfig() and signature(file) is None
    file.write_text('lan = "approved"\n')
    first = signature(file)
    assert read(file).mode is Mode.APPROVED and read(file).networks == ()
    file.write_text('lan = "private"\n')  # the same size: the time or inode tells it apart
    assert signature(file) != first or read(file).mode is Mode.PRIVATE
    file.write_text("lan = [\n")
    with pytest.raises(ConfigUnreadable):
        read(file)


def test_network_identity_compares_router_and_mac() -> None:
    a = Network(IPv4Interface("192.168.77.20/24").network, IPv4Address("192.168.77.1"), HOME_MAC)
    b = Network(a.subnet, a.gateway, "02:00:5e:00:53:99")
    assert a.same_place(b) and a != b
