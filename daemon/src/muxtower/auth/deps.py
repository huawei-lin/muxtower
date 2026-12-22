"""FastAPI dependencies that authenticate a request or WebSocket with a device token."""

from typing import Annotated

from fastapi import Depends, HTTPException, Request
from starlette.requests import HTTPConnection

from muxtower.auth.failed import FailedTokens
from muxtower.auth.ports import CLI_TOKEN_NAME, DeviceToken
from muxtower.auth.service import TokenService
from muxtower.security.middleware import mark
from muxtower.security.models import FailureKind, NotAGuess

WS_SUBPROTOCOL = "muxtower"
# On every 401 muxtower itself sends, so a client can tell "this daemon rejected the token" from "a
# proxy or gate in front of it refused the request" (which says nothing about the token).
DAEMON_AUTH_HEADER = {"X-Muxtower-Auth": "invalid-credentials"}

# What the `muxtower` command (`cli/`) writes with its token: `run`, `pair` (a code, joining or leaving a hub,
# revoking a device), `trigger`, starting interrupted sessions again, `restore-continued`. Any process of the
# owner's can read that token, an agent's too: it reads anything, writes only these, and starts a session here only,
# on no node (`sessions/routes.py`). Anything else written is a device's, the owner's.
CLI_WRITES = frozenset(
    {
        ("POST", "/v1/sessions"),
        ("POST", "/v1/recovery"),
        ("POST", "/v1/continued/restore"),
        ("POST", "/v1/triggers/fire-by-name"),
        ("POST", "/v1/pair/codes"),
        ("POST", "/v1/hub"),
        ("DELETE", "/v1/hub"),
        ("DELETE", "/v1/devices/{name}"),
    }
)
READS = frozenset({"GET", "HEAD"})
NOT_THE_CLIS = "the muxtower command's token cannot do this: it is a device's, the owner's (pair one: muxtower pair)"


def get_token_service(request: Request) -> TokenService:
    service: TokenService = request.app.state.tokens
    return service


def verified(conn: HTTPConnection, tokens: TokenService, presented: str) -> DeviceToken | None:
    """The device whose token was presented: the one way a request's token is checked, as the limiter on failed
    tokens has a say in what is compared."""
    failed: FailedTokens = conn.app.state.failed_tokens
    guessable = bool(presented and tokens.guessable) and failed.may_guess(conn)
    device = tokens.verify(presented, guessable=guessable)
    if device is not None:
        if tokens.is_guessable(device):
            failed.worked(conn)
        failed.released(conn)  # now, not at the request's end: a stream's is hours away
    return device


def require_device(request: Request, tokens: Annotated[TokenService, Depends(get_token_service)]) -> DeviceToken:
    scheme, _, presented = request.headers.get("authorization", "").partition(" ")
    device = verified(request, tokens, presented) if scheme.lower() == "bearer" else None
    if device is None:
        mark(request.scope, FailureKind.DEVICE_TOKEN if presented.strip() else NotAGuess.NO_CREDENTIAL)
        raise HTTPException(status_code=401, detail="missing or invalid bearer token", headers=DAEMON_AUTH_HEADER)
    if device.name == CLI_TOKEN_NAME and request.method not in READS:
        route = request.scope.get("route")
        if (request.method, getattr(route, "path", None)) not in CLI_WRITES:
            # 409, an ordinary refusal: the token is a valid one (401/403 are only for a wrong credential, which a
            # log watcher counts as guessing: docs/security.md).
            raise HTTPException(status_code=409, detail=NOT_THE_CLIS)
    return device


def require_owner_device(device: Annotated[DeviceToken, Depends(require_device)]) -> DeviceToken:
    """A device's token, not the `muxtower` command's: what only the owner reads (409 for the command's, a valid
    token refused for its kind)."""
    if device.name == CLI_TOKEN_NAME:
        raise HTTPException(status_code=409, detail=NOT_THE_CLIS)
    return device


def is_cli(device: DeviceToken) -> bool:
    """The `muxtower` command's token (`CLI_WRITES`), not a device's."""
    return device.name == CLI_TOKEN_NAME


CurrentDevice = Annotated[DeviceToken, Depends(require_device)]
OwnerDevice = Annotated[DeviceToken, Depends(require_owner_device)]
