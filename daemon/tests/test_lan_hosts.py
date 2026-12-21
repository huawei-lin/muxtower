"""On LAN mode's listeners a request must name this machine (DNS rebinding is refused); elsewhere Host is free."""

from typing import Any

from muxtower.lan.hosts import LanHostCheck


class Lan:
    def guards(self, local: str | None) -> bool:
        return local == "192.168.77.20"

    def host_allowed(self, host: str | None) -> bool:
        return host in ("build-box.local:8731", "192.168.77.20:8731")


async def call(kind: str, server: str, host: str) -> tuple[list[dict[str, Any]], bool]:
    reached = False
    sent: list[dict[str, Any]] = []

    async def app(scope: Any, receive: Any, send: Any) -> None:
        nonlocal reached
        reached = True

    async def receive() -> dict[str, Any]:
        return {"type": "websocket.connect"}

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)

    scope = {"type": kind, "server": (server, 8731), "headers": [(b"host", host.encode())], "path": "/v1/me"}
    await LanHostCheck(app, Lan())(scope, receive, send)  # type: ignore[arg-type]
    return sent, reached


async def test_lan_listener_refuses_a_foreign_host() -> None:
    sent, reached = await call("http", "192.168.77.20", "evil.example:8731")
    assert not reached and sent[0]["status"] == 421
    sent, reached = await call("websocket", "192.168.77.20", "evil.example:8731")
    assert not reached and sent == [{"type": "websocket.close", "code": 1008}]


async def test_lan_listener_lets_its_own_names_through() -> None:
    for host in ("build-box.local:8731", "192.168.77.20:8731"):
        sent, reached = await call("http", "192.168.77.20", host)
        assert reached and sent == []


async def test_other_listeners_are_not_checked() -> None:
    sent, reached = await call("http", "127.0.0.1", "evil.example")
    assert reached and sent == []
