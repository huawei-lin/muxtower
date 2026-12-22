"""The router's MAC address from recorded, made-up ARP output, and asking again for one that is not there yet."""

import errno
import socket
import sys
from collections.abc import Callable
from ipaddress import IPv4Address, IPv4Interface

import pytest

from muxtower.lan.commands import CommandFailed, CommandTimeout, ScanError, run_command
from muxtower.lan.identify import GIVE_UP, PROBES, Ports, identify
from muxtower.lan.router import Lookup, Sent, Unknown, find, linux_arp, mac_router, next_step, probe_router
from muxtower.lan.scan import Interface, Scan, mac_gateways, scan

GATEWAY = IPv4Address("192.0.2.168")
MAC = "7a:00:5e:00:53:0a"
SCOPED = "? (192.0.2.168) at 7a:0:5e:0:53:a on en0 ifscope [ethernet]\n"
INCOMPLETE = "? (192.0.2.168) at (incomplete) on en0 ifscope [ethernet]\n"
OTHER = "? (192.0.2.168) at 7a:0:5e:0:53:a on en1 ifscope [ethernet]\n"
NO_ENTRY = "192.0.2.168 (192.0.2.168) -- no entry\n"


@pytest.mark.parametrize(
    ("output", "expected"),
    [
        (SCOPED, Lookup(MAC)),  # short octets, a locally administered address
        ("? (192.0.2.168) at 7a:0:5e:0:53:a on en0 permanent [ethernet]\n", Lookup(MAC)),
        (INCOMPLETE, Lookup(why=Unknown.INCOMPLETE)),
        (INCOMPLETE + SCOPED, Lookup(MAC)),  # a scoped and an unscoped entry, in either order
        (INCOMPLETE.replace("en0", "en1") + SCOPED, Lookup(MAC)),
        (OTHER, Lookup(why=Unknown.OTHER_INTERFACE)),
        (INCOMPLETE.replace("en0", "en1"), Lookup(why=Unknown.NO_ENTRY)),
        ("", Lookup(why=Unknown.NO_ENTRY)),
    ],
)
def test_macos_arp_output(output: str, expected: Lookup) -> None:
    assert mac_router(GATEWAY, "en0", lambda argv: output) == expected


@pytest.mark.parametrize(
    ("error", "why"),
    [
        (CommandFailed("exit 1", NO_ENTRY), Unknown.NO_ENTRY),  # macOS arp exits 1 when there is none
        (CommandFailed("exit 1", ""), Unknown.COMMAND),
        (CommandTimeout("slow"), Unknown.TIMEOUT),
        (ScanError("no such command"), Unknown.COMMAND),
    ],
)
def test_macos_arp_failures_are_told_apart(error: ScanError, why: Unknown) -> None:
    def fail(argv: list[str]) -> str:
        raise error

    assert mac_router(GATEWAY, "en0", fail) == Lookup(why=why)


def test_a_failed_command_keeps_what_it_printed() -> None:
    with pytest.raises(CommandFailed) as failed:
        run_command([sys.executable, "-c", "print('-- no entry'); raise SystemExit(1)"])
    assert "no entry" in failed.value.output


def test_macos_routes_pair_each_interface_with_its_own_router() -> None:
    routes = """Destination        Gateway            Flags               Netif Expire
default            link#22            UCSg                utun3
default            192.0.2.168        UGScg                 en0
default            198.51.100.7       UGScIg                en1
default            192.0.2.1          UGScIg                en0
192.0.2.168        7a:0:5e:0:53:a     UHLWIir               en0   1180
192.0.2.168/32     link#6             UCS                   en0      !
"""
    assert mac_gateways(routes) == {"en0": GATEWAY, "en1": IPv4Address("198.51.100.7")}


def test_linux_arp_states() -> None:
    table = """IP address       HW type     Flags       HW address            Mask     Device
192.0.2.168      0x1         0x2         7A:00:5E:00:53:0A     *        wlan0
198.51.100.7     0x1         0x0         00:00:00:00:00:00     *        eth0
"""
    entries = linux_arp(table)
    assert find(entries, GATEWAY, "wlan0") == Lookup(MAC)
    assert find(entries, GATEWAY, "eth0") == Lookup(why=Unknown.OTHER_INTERFACE)
    assert find(entries, IPv4Address("198.51.100.7"), "eth0") == Lookup(why=Unknown.INCOMPLETE)
    assert find(entries, IPv4Address("192.0.2.9"), "eth0") == Lookup(why=Unknown.NO_ENTRY)


def test_an_unreadable_linux_table_is_a_failed_lookup() -> None:
    def read(path: str) -> str:
        if path == "/proc/net/arp":
            raise ScanError("cannot read")
        if path == "/proc/net/route":
            return "Iface\n" + "wlan0\t00000000\tA84DA8C0\t0003\t0\t0\t100\t00000000\t0\t0\t0\n"
        return "1\n"

    found = scan("linux", run=lambda argv: "2: wlan0    inet 192.168.77.20/24 scope global wlan0\n", read=read)
    assert [(str(i.gateway), i.why) for i in found.interfaces] == [("192.168.77.168", Unknown.COMMAND)]


# --- asking again ----------------------------------------------------------------------------------------------

HOTSPOT = IPv4Address("192.168.77.168")


def wifi(
    mac: str | None = None, why: Unknown | None = Unknown.INCOMPLETE, address: str = "192.168.77.20/24"
) -> Interface:
    return Interface("en0", True, (IPv4Interface(address),), HOTSPOT, mac, None if mac else why)


class Fake:
    """A clock that only sleeping moves, and a router that answers the `answers`-th datagram (0: none)."""

    def __init__(self, answers: int = 0, sent: Callable[[int], Sent] = lambda n: Sent.SENT) -> None:
        self.now, self.answers, self.sent = 100.0, answers, sent
        self.probes: list[float] = []
        self.failing = 0
        self.after = wifi(MAC)

    def probe(self, gateway: IPv4Address, source: IPv4Address) -> Sent:
        assert (str(gateway), str(source)) == ("192.168.77.168", "192.168.77.20")
        self.probes.append(self.now)
        return self.sent(len(self.probes))

    def scan(self) -> Scan:
        if self.failing:
            self.failing -= 1
            raise ScanError("cannot run ifconfig")
        return Scan((self.after if self.answers and len(self.probes) >= self.answers else wifi(),))

    def sleep(self, seconds: float) -> None:
        self.now += seconds

    def identify(self, found: Scan) -> Interface:
        return identify(found, Ports(self.scan, self.probe, self.sleep, lambda: self.now)).interfaces[0]


def test_a_router_that_misses_the_first_request_is_asked_again() -> None:
    """The owner's failure: one datagram is one ARP request on macOS, so waiting longer for it never helps."""
    fake = Fake(answers=3)
    assert fake.identify(Scan((wifi(),))).mac == MAC
    assert len(fake.probes) == 3
    assert all(later - earlier >= 1 for earlier, later in zip(fake.probes, fake.probes[1:], strict=False))


def test_asking_ends() -> None:
    fake = Fake()
    result = fake.identify(Scan((wifi(),)))
    assert result.mac is None and result.why is Unknown.INCOMPLETE
    assert len(fake.probes) == PROBES and fake.now - 100 <= GIVE_UP + 1


def test_a_known_router_is_not_asked() -> None:
    fake = Fake()
    assert fake.identify(Scan((wifi(MAC),))).mac == MAC and fake.probes == [] and fake.now == 100


def test_a_failed_look_is_tried_again() -> None:
    fake = Fake(answers=1)
    fake.failing = 2
    assert fake.identify(Scan((wifi(),))).mac == MAC


@pytest.mark.parametrize(
    ("sent", "why"),
    [
        ([Sent.REFUSED] * 5, Unknown.REFUSED),  # a denial holds every time
        # Run again right after a failure, on macOS: this send starts the 20 s in which the rest fail.
        ([Sent.REFUSED] + [Sent.DOWN] * 4, Unknown.DOWN),
        ([Sent.DOWN] * 5, Unknown.DOWN),  # the daemon's own probe, or `expose`, gave the address up before
        ([Sent.DOWN] * 4 + [Sent.SENT], Unknown.INCOMPLETE),
        ([Sent.SENT] + [Sent.REFUSED] * 4, Unknown.INCOMPLETE),
        ([Sent.FAILED] * 5, Unknown.UNSENT),
        ([Sent.REFUSED] + [Sent.FAILED] * 4, Unknown.UNSENT),
    ],
)
def test_what_became_of_the_datagrams_says_why(sent: list[Sent], why: Unknown) -> None:
    assert Fake(sent=lambda n: sent[n - 1]).identify(Scan((wifi(),))).why is why


def test_a_lookup_that_failed_is_said_before_the_datagrams() -> None:
    fake = Fake(sent=lambda n: Sent.REFUSED)
    fake.failing = 1000
    assert fake.identify(Scan((wifi(why=Unknown.TIMEOUT),))).why is Unknown.TIMEOUT


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        (None, Sent.SENT),
        (errno.EHOSTDOWN, Sent.DOWN),
        (errno.EHOSTUNREACH, Sent.REFUSED),
        (errno.EPERM, Sent.REFUSED),
        (errno.ENETUNREACH, Sent.FAILED),
    ],
)
def test_a_probe_says_how_the_send_failed(code: int | None, expected: Sent, monkeypatch: pytest.MonkeyPatch) -> None:
    class Socket:
        def __enter__(self) -> "Socket":
            return self

        def __exit__(self, *_: object) -> None: ...

        def bind(self, address: object) -> None: ...

        def sendto(self, data: bytes, address: object) -> None:
            assert (data, address) == (b"", ("192.0.2.168", 9))
            if code is not None:
                raise OSError(code, "made up")

    monkeypatch.setattr(socket, "socket", lambda *_: Socket())
    assert probe_router(GATEWAY, IPv4Address("192.0.2.107")) is expected


def test_a_network_joined_meanwhile_is_not_taken() -> None:
    fake = Fake(answers=1)
    fake.after = wifi("02:00:5e:00:53:99", address="192.168.77.99/24")
    assert fake.identify(Scan((wifi(),))).mac is None


def test_one_next_step_for_each_failure() -> None:
    for platform in ("darwin", "linux"):
        for why in Unknown:
            step = next_step(why, GATEWAY, platform)
            assert step.endswith("then run `muxtower expose lan`.") and "moment" not in step
    assert "Local Network" in next_step(Unknown.REFUSED, GATEWAY, "darwin")
    assert "arp -n 192.0.2.168" in next_step(Unknown.TIMEOUT, GATEWAY, "darwin")
    refused = next_step(Unknown.REFUSED, GATEWAY, "linux")
    assert refused.startswith("A firewall or a missing route may be blocking sends to the router")
    assert "ping" not in next_step(Unknown.REFUSED, GATEWAY, "linux")
    for platform in ("darwin", "linux"):  # an address given up is no missing permission
        assert next_step(Unknown.DOWN, GATEWAY, platform) == "Wait 20 s, then run `muxtower expose lan`."
