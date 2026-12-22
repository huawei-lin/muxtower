"""The credential a request presents, read in one place: what checks it and what counts it (`auth/failed.py`) see the
same one."""

from starlette.requests import HTTPConnection

from muxtower.auth.stream_cookie import COOKIE_NAME

WS_BEARER_PREFIX = "bearer."
QUERY_TOKEN = "access_token"  # noqa: S105 - a parameter name, not a secret


def offered_protocols(conn: HTTPConnection) -> list[str]:
    return [p.strip() for p in conn.headers.get("sec-websocket-protocol", "").split(",") if p.strip()]


def subprotocol_token(conn: HTTPConnection) -> str:
    """A WebSocket's `bearer.<token>` subprotocol, or empty."""
    return next(
        (p.removeprefix(WS_BEARER_PREFIX) for p in offered_protocols(conn) if p.startswith(WS_BEARER_PREFIX)), ""
    )


def socket_token(conn: HTTPConnection) -> str:
    """What a stream socket offers as a token: its subprotocol, else `?access_token=`."""
    return subprotocol_token(conn) or conn.query_params.get(QUERY_TOKEN, "")


def presented(conn: HTTPConnection) -> str:
    """The credential itself, whatever carries it: the same token is the same text over HTTP and a WebSocket."""
    if conn.scope["type"] == "websocket":
        return socket_token(conn) or conn.cookies.get(COOKIE_NAME, "")
    return conn.headers.get("authorization", "").partition(" ")[2]
