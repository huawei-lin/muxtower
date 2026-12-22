"""What this machine's Tailscale serves to the daemon, read from `tailscale status --json` and `tailscale serve
status --json`. Pure; the JSON itself is dropped. A shape not known here raises `UnknownShape`."""

import re
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

from muxtower.infra.tailscale import proxies_to
from muxtower.net import INVALID, normal

FUNNEL_PORTS = frozenset({443, 8443, 10000})  # the ports Funnel takes

Version = tuple[int, int, int]


class UnknownShape(Exception):
    """JSON unlike what this code knows."""


@dataclass(frozen=True)
class ServedPort:
    port: int
    funnel: bool
    # The handler's own proxy text, when `tailscale serve` can be run again for this port and change nothing but
    # Funnel; None: something else is on the port too, or it is served another way.
    alone: str | None = None


@dataclass(frozen=True)
class TailnetState:
    name: str
    addresses: tuple[str, ...]
    ports: tuple[ServedPort, ...]
    daemon_version: Version | None = None  # tailscaled's

    def url(self, port: int) -> str:
        return f"https://{self.name}" + ("" if port == 443 else f":{port}")


def version_of(text: object) -> Version | None:
    found = re.match(r"\s*(\d{1,4})\.(\d{1,4})\.(\d{1,4})(?!\d)", text) if isinstance(text, str) else None
    return (int(found[1]), int(found[2]), int(found[3])) if found else None


def floor(proxy: str, port: int) -> Version | None:
    """The first Tailscale that, asked to serve `proxy` again, stores it unchanged and takes only Funnel away
    (`cmd/tailscale/cli/serve_v2.go`, `ipn/serve.go`). None: no version is known to."""
    return {
        f"http://127.0.0.1:{port}": (1, 52, 0),
        f"http://localhost:{port}": (1, 70, 0),  # older ones store 127.0.0.1
        f"http://[::1]:{port}": (1, 106, 0),  # older ones refuse it, or drop its brackets
    }.get(proxy)


def _dict(value: object) -> dict[str, Any]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise UnknownShape
    return value


def _port(host_port: str) -> int:
    port = host_port.rpartition(":")[2]
    if not port.isdigit():
        raise UnknownShape
    return int(port)


def _on(config: dict[str, Any], port: int) -> Iterator[str]:
    """Everything a serve config holds for `port`, by where it is."""
    if str(port) in _dict(config.get("TCP")):
        yield "tcp"
    yield from (f"web {hp}" for hp in _dict(config.get("Web")) if _port(hp) == port)
    yield from (f"funnel {hp}" for hp in _dict(config.get("AllowFunnel")) if _port(hp) == port)


def _served(config: dict[str, Any], name: str, own: int) -> dict[int, bool]:
    """The https ports of `name` that reach our port `own`, and whether Funnel is on there."""
    found: list[int] = []
    tcp = _dict(config.get("TCP"))
    for hp, web in _dict(config.get("Web")).items():
        port = _port(hp)
        root = _dict(_dict(_dict(web).get("Handlers")).get("/"))
        https = _dict(tcp.get(str(port))).get("HTTPS") is True
        if hp == f"{name}:{port}" and https and proxies_to(root.get("Proxy"), own):
            found.append(port)
    for text, handler in tcp.items():
        if text.isdigit() and proxies_to(_dict(handler).get("TCPForward"), own):
            found.append(int(text))
    funnel = _dict(config.get("AllowFunnel"))
    return {port: funnel.get(f"{name}:{port}") is True for port in found}


def _alone(config: dict[str, Any], name: str, port: int, own: int) -> str | None:
    """The proxy text of a port that holds one plain web handler to us and nothing else of anyone's."""
    host = f"{name}:{port}"
    others = [*_dict(config.get("Foreground")).values(), *_dict(config.get("Services")).values()]
    if port not in FUNNEL_PORTS or any(True for other in others for _ in _on(_dict(other), port)):
        return None
    if any(_dict(service).get("Tun") for service in _dict(config.get("Services")).values()):
        return None  # a service that takes every port
    if set(_on(config, port)) != {"tcp", f"web {host}", f"funnel {host}"}:
        return None
    if _dict(config["TCP"])[str(port)] != {"HTTPS": True}:
        return None
    web = _dict(config["Web"][host])
    handlers = _dict(web.get("Handlers"))
    proxy = _dict(handlers.get("/")).get("Proxy")
    if set(web) != {"Handlers"} or handlers != {"/": {"Proxy": proxy}} or not isinstance(proxy, str):
        return None
    return proxy if floor(proxy, own) else None


def parse(status: object, serve: object, own: int) -> TailnetState:
    """`own`: the daemon's port."""
    top = _dict(status)
    me = _dict(top.get("Self"))
    name, ips = me.get("DNSName"), me.get("TailscaleIPs")
    if not isinstance(name, str) or not name.rstrip(".") or not isinstance(ips, list | None):
        raise UnknownShape
    name = name.rstrip(".").lower()
    config = _dict(serve)
    ports = _served(config, name, own)
    for temporary in _dict(config.get("Foreground")).values():  # `tailscale funnel` running in a terminal
        for port, funnel in _served(_dict(temporary), name, own).items():
            ports[port] = funnel or ports.get(port, False)
    return TailnetState(
        name=name,
        addresses=tuple(a for a in (normal(str(ip)) for ip in ips or []) if a != INVALID),
        ports=tuple(ServedPort(p, on, _alone(config, name, p, own) if on else None) for p, on in sorted(ports.items())),
        daemon_version=version_of(top.get("Version")),
    )
