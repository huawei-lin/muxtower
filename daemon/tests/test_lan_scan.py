"""Reading this machine's networks and its .local name from what Linux and macOS print (made-up machines)."""

from ipaddress import IPv4Address, IPv4Interface

import pytest

from muxtower.lan.name import avahi_name, local_name, resolved_responds
from muxtower.lan.networks import Network, mac_address, parse_network
from muxtower.lan.scan import (
    Interface,
    ScanError,
    linux_addresses,
    linux_arp,
    linux_gateways,
    mac_arp,
    mac_gateways,
    mac_interfaces,
    scan,
)

IP_ADDR = """1: lo    inet 127.0.0.1/8 scope host lo\\       valid_lft forever preferred_lft forever
2: eth0    inet 192.168.77.20/24 brd 192.168.77.255 scope global dynamic eth0\\       valid_lft 86000sec
2: eth0    inet6 fd00:77::20/64 scope global\\       valid_lft forever preferred_lft forever
3: wlan0    inet 10.20.30.40/24 brd 10.20.30.255 scope global wlan0\\       valid_lft forever
4: docker0    inet 172.17.0.1/16 brd 172.17.255.255 scope global docker0\\       valid_lft forever
5: tailscale0    inet 100.64.1.2/32 scope global tailscale0\\       valid_lft forever
6: eth1@if7    inet 169.254.3.4/16 scope link eth1\\       valid_lft forever
8: wg0    inet 10.66.0.2/32 scope global wg0\\       valid_lft forever
"""

ROUTE = """Iface\tDestination\tGateway \tFlags\tRefCnt\tUse\tMetric\tMask\t\tMTU\tWindow\tIRTT
eth0\t00000000\t014DA8C0\t0003\t0\t0\t100\t00000000\t0\t0\t0
wlan0\t00000000\t011E140A\t0003\t0\t0\t600\t00000000\t0\t0\t0
wlan0\t00000000\t021E140A\t0003\t0\t0\t50\t00000000\t0\t0\t0
eth0\t004DA8C0\t00000000\t0001\t0\t0\t100\t00FFFFFF\t0\t0\t0
"""

ARP = """IP address       HW type     Flags       HW address            Mask     Device
192.168.77.1     0x1         0x2         02:00:5e:00:53:01     *        eth0
10.20.30.2       0x1         0x0         00:00:00:00:00:00     *        wlan0
"""

IFCONFIG = """lo0: flags=8049<UP,LOOPBACK,RUNNING,MULTICAST> mtu 16384
\tinet 127.0.0.1 netmask 0xff000000
en0: flags=8863<UP,BROADCAST,SMART,RUNNING,SIMPLEX,MULTICAST> mtu 1500
\tether 02:00:5e:00:53:20
\tinet6 fe80::1%en0 prefixlen 64 secured scopeid 0x6
\tinet 192.168.77.21 netmask 0xffffff00 broadcast 192.168.77.255
utun3: flags=8051<UP,POINTOPOINT,RUNNING,MULTICAST> mtu 1380
\tinet 10.66.0.3 --> 10.66.0.3 netmask 0xffffffff
bridge100: flags=8863<UP,BROADCAST,SMART,RUNNING,SIMPLEX,MULTICAST> mtu 1500
\tether 02:00:5e:00:53:30
\tinet 192.168.64.1 netmask 0xffffff00 broadcast 192.168.64.255
"""

NETSTAT = """Routing tables

Internet:
Destination        Gateway            Flags               Netif Expire
default            link#22            UCSIg               utun3
default            192.168.77.1       UGScIg                en0
127                127.0.0.1          UCS                   lo0
"""


def test_linux_addresses_keep_private_ipv4_with_their_prefix() -> None:
    found = linux_addresses(IP_ADDR)
    assert found["eth0"] == [IPv4Interface("192.168.77.20/24")]
    assert found["wlan0"] == [IPv4Interface("10.20.30.40/24")]
    assert "lo" not in found and "tailscale0" not in found and "eth1" not in found  # loopback, CGNAT, link-local
    assert found["wg0"] == [IPv4Interface("10.66.0.2/32")]  # private, but a tunnel: `usable` drops it


def test_linux_gateways_per_interface_lowest_metric() -> None:
    assert linux_gateways(ROUTE) == {"eth0": IPv4Address("192.168.77.1"), "wlan0": IPv4Address("10.20.30.2")}


def test_linux_arp_reads_complete_entries_only() -> None:
    assert linux_arp(ARP) == {("192.168.77.1", "eth0"): "02:00:5e:00:53:01"}


def test_a_linux_scan_from_its_parts() -> None:
    files = {
        "/proc/net/route": ROUTE,
        "/proc/net/arp": ARP,
        "/sys/class/net/eth0/type": "1\n",
        "/sys/class/net/wlan0/type": "1\n",
        "/sys/class/net/docker0/type": "1\n",
        "/sys/class/net/wg0/type": "65534\n",
    }

    def read(path: str) -> str:
        if path not in files:
            raise ScanError(path)
        return files[path]

    found = scan("linux", run=lambda argv: IP_ADDR, read=read)
    usable = {i.name: i for i in found.usable()}
    assert set(usable) == {"eth0", "wlan0"}  # docker0 is virtual, wg0 not Ethernet
    assert usable["eth0"].networks() == [
        ("192.168.77.20", Network(IPv4Interface("192.168.77.20/24").network, IPv4Address("192.168.77.1"),
                                  "02:00:5e:00:53:01"))
    ]  # fmt: skip
    assert usable["wlan0"].mac is None  # an incomplete ARP entry: not identified


def test_mac_interfaces_routes_and_arp() -> None:
    found = mac_interfaces(IFCONFIG)
    assert found["en0"] == (True, [IPv4Interface("192.168.77.21/24")])
    assert found["utun3"] == (False, [IPv4Interface("10.66.0.3/32")])
    assert mac_gateways(NETSTAT) == {"en0": IPv4Address("192.168.77.1")}  # a VPN's link#22 is no router
    assert mac_arp("? (192.168.77.1) at 2:0:5e:0:53:1 on en0 ifscope [ethernet]\n") == "02:00:5e:00:53:01"
    assert mac_arp("? (192.168.77.1) at (incomplete) on en0 ifscope [ethernet]\n") is None
    assert mac_arp("192.168.77.1 (192.168.77.1) -- no entry\n") is None


def test_a_macos_scan_asks_arp_for_its_router() -> None:
    answers = {
        "/sbin/ifconfig": IFCONFIG,
        "/usr/sbin/netstat": NETSTAT,
        "/usr/sbin/arp": "? (192.168.77.1) at 2:0:5e:0:53:1 on en0 ifscope [ethernet]\n",
    }
    found = scan("darwin", run=lambda argv: answers[argv[0]])
    assert [(i.name, i.mac) for i in found.usable()] == [("en0", "02:00:5e:00:53:01")]  # bridge100 is virtual


def test_a_failed_command_is_a_scan_error() -> None:
    def fail(argv: list[str]) -> str:
        raise ScanError("no ip")

    with pytest.raises(ScanError):
        scan("linux", run=fail, read=lambda path: "")


def test_usable_needs_ethernet_and_no_virtual_name() -> None:
    address = (IPv4Interface("10.20.30.40/24"),)
    assert Interface("enp3s0", True, address).usable
    assert not Interface("ppp0", False, address).usable
    assert not Interface("vethab12", True, address).usable


def test_mac_addresses_and_network_strings() -> None:
    assert mac_address("02:00:5E:00:53:01") == "02:00:5e:00:53:01"
    assert mac_address("00:00:00:00:00:00") is None
    assert mac_address("not-a-mac") is None
    network = parse_network("192.168.77.0/24 via 192.168.77.1 at 02:00:5E:00:53:01")
    assert network is not None and str(network) == "192.168.77.0/24 via 192.168.77.1 at 02:00:5e:00:53:01"
    assert str(parse_network("10.9.0.0/24 via none")) == "10.9.0.0/24 via none"
    for bad in (
        "192.168.77.0/24 via 192.168.77.1",  # a router without its MAC address
        "192.168.77.5/24 via 192.168.77.1 at 02:00:5e:00:53:01",  # not a network address
        "203.0.113.0/24 via 203.0.113.1 at 02:00:5e:00:53:01",  # public
        "100.64.0.0/24 via none",  # CGNAT
        "192.168.77.0/24 via 192.168.78.1 at 02:00:5e:00:53:01",  # router outside the subnet
        "10.0.0.0/7 via none",
        "",
        42,
    ):
        assert parse_network(bad) is None, bad


def test_local_name_on_each_system() -> None:
    assert local_name("darwin", run=lambda argv: "build-box\n") == "build-box.local"
    assert avahi_name('s "build-box-2.local"\n') == "build-box-2.local"
    assert local_name("linux", run=lambda argv: 's "build-box.local"\n') == "build-box.local"

    def resolved_only(argv: list[str]) -> str:
        if argv[0] == "busctl":
            raise ScanError("no avahi")
        return "Global: no\nLink 2 (eth0): yes\nLink 3 (wlan0): no\n"

    assert local_name("linux", run=resolved_only, hostname="build-box.example.com") == "build-box.local"
    assert not resolved_responds("Global: yes\nLink 2 (eth0): resolve\n")

    def nothing(argv: list[str]) -> str:
        raise ScanError("none")

    assert local_name("linux", run=nothing) is None
    assert local_name("darwin", run=nothing) is None
