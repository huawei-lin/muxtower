"""On LAN mode's own listeners, a request must name this machine in its Host header: one of its LAN addresses,
its .local name or `lan_name`. A page whose DNS name was pointed at this machine's address (DNS rebinding) is
refused before any route: 421 Misdirected Request (not 401/403, which a log watcher counts as guessing), and a
WebSocket is closed before it is accepted. The primary listener (loopback, a proxy, Tailscale) and the fixed
`extra_hosts` listeners are not checked."""

from starlette.types import ASGIApp, Receive, Scope, Send

from muxtower.lan.service import LanService

BODY = b"This address does not serve muxtower under that name.\n"


class LanHostCheck:
    def __init__(self, app: ASGIApp, lan: LanService) -> None:
        self.app = app
        self.lan = lan

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] in ("http", "websocket"):
            server = scope.get("server")
            if server and self.lan.guards(server[0]) and not self.lan.host_allowed(_host(scope)):
                await _refuse(scope, receive, send)
                return
        await self.app(scope, receive, send)


def _host(scope: Scope) -> str | None:
    for key, value in scope.get("headers", []):
        if key == b"host":
            return str(value.decode("latin-1"))
    return None


async def _refuse(scope: Scope, receive: Receive, send: Send) -> None:
    if scope["type"] == "websocket":
        await receive()  # websocket.connect
        await send({"type": "websocket.close", "code": 1008})
        return
    headers = [(b"content-type", b"text/plain; charset=utf-8"), (b"content-length", str(len(BODY)).encode())]
    await send({"type": "http.response.start", "status": 421, "headers": headers})
    await send({"type": "http.response.body", "body": BODY})
