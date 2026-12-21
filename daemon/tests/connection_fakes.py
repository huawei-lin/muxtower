"""A made-up tailnet, for the connection path's tests."""

from typing import Any

from muxtower.connection.models import TurnOffError
from muxtower.connection.ports import TailscaleUnread
from muxtower.connection.serve_config import TailnetState, Version, parse

NAME = "build-box.tail0000.ts.net"
PORT = 8731
TARGET = f"http://127.0.0.1:{PORT}"


def status(version: str = "1.106.0-t0000") -> dict[str, Any]:
    ips = ["100.64.0.10", "fd7a:115c:a1e0::10"]
    return {"BackendState": "Running", "Version": version, "Self": {"DNSName": f"{NAME}.", "TailscaleIPs": ips}}


def serving(port: int = 443, funnel: bool = True, proxy: str = TARGET, **more: Any) -> dict[str, Any]:
    host = f"{NAME}:{port}"
    config: dict[str, Any] = {
        "TCP": {str(port): {"HTTPS": True}},
        "Web": {host: {"Handlers": {"/": {"Proxy": proxy}}}},
    }
    if funnel:
        config["AllowFunnel"] = {host: True}
    return {**config, **more}


class NoTailscale:
    """A machine without Tailscale: what every app a test builds has (`conftest.no_real_tailscale`)."""

    def state(self, port: int) -> TailnetState:
        raise TailscaleUnread("Tailscale is not installed")

    def cli_version(self) -> Version | None:
        return None

    def serve(self, https: int, proxy: str) -> TurnOffError | None:
        return TurnOffError.NOT_RUNNING


class FakeTailscale:
    def __init__(self, serve: object = None, version: str = "1.106.0-t0000", cli: Version | None = (1, 106, 0)) -> None:
        self.config: object = serving() if serve is None else serve
        self.version = version
        self.cli = cli
        self.unread: str | None = None
        self.says: TurnOffError | None = None  # what `serve` answers
        self.works = True  # whether `serve` takes Funnel off
        self.after: str | None = None  # unread once served
        self.reads = 0
        self.served: list[tuple[int, str]] = []

    def state(self, port: int) -> TailnetState:
        self.reads += 1
        if self.unread:
            raise TailscaleUnread(self.unread)
        return parse(status(self.version), self.config, port)

    def cli_version(self) -> Version | None:
        return self.cli

    def serve(self, https: int, proxy: str) -> TurnOffError | None:
        self.served.append((https, proxy))
        if self.works and isinstance(self.config, dict):
            self.config = {k: v for k, v in self.config.items() if k != "AllowFunnel"}
        self.unread = self.after
        return self.says
