"""Private addresses offered by expose lan and allowed as extra listeners."""

import ipaddress
import subprocess
import sys

ALL_IPV4 = "0.0.0.0"  # noqa: S104 - only by explicit opt-in
PRIVATE = tuple(ipaddress.ip_network(cidr) for cidr in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7"))
VIRTUAL = (
    "lo",
    "docker",
    "br-",
    "bridge",
    "virbr",
    "veth",
    "vmnet",
    "vbox",
    "tailscale",
    "utun",
    "tun",
    "tap",
    "wg",
    "awdl",
    "llw",
    "gif",
    "stf",
    "vnet",
    "zt",
    "podman",
    "cni",
    "flannel",
    "lxc",
    "dummy",
    "vxlan",
)


def private_ip(value: object) -> str | None:
    if not isinstance(value, str) or "%" in value:
        return None
    try:
        ip = ipaddress.ip_address(value)
    except ValueError:
        return None
    return str(ip) if any(ip in network for network in PRIVATE) else None


def addresses(output: str) -> dict[str, str]:
    """Both ip addr and ifconfig indent address lines under an interface heading."""
    found = {}
    interface = ""
    for line in output.splitlines():
        fields = line.split()
        if not fields:
            continue
        if not line[0].isspace():
            name = fields[1] if fields[0].endswith(":") and fields[0][:-1].isdigit() and len(fields) > 1 else fields[0]
            interface = name.rstrip(":").split("@")[0]
        elif interface and len(fields) > 1 and fields[0] in ("inet", "inet6"):
            if ip := private_ip(fields[1].split("/")[0]):
                if ip not in found or not interface.startswith(VIRTUAL):
                    found[ip] = interface
    return found


def menu_addresses(assigned: dict[str, str]) -> dict[str, str]:
    """Only suggestions hide virtual interfaces. An explicit choice can use any assigned private IP."""
    return {ip: name for ip, name in assigned.items() if not name.startswith(VIRTUAL)}


def lan_addresses() -> dict[str, str]:
    command = ["/sbin/ifconfig", "-a"] if sys.platform == "darwin" else ["ip", "addr", "show"]
    try:
        return addresses(subprocess.run(command, capture_output=True, text=True, check=True, timeout=5).stdout)  # noqa: S603
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError(f"Cannot list interfaces with {command[0]}") from exc


def http_url(ip: str, port: int) -> str:
    return f"http://[{ip}]:{port}" if ":" in ip else f"http://{ip}:{port}"
