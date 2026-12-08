from collections.abc import Callable, Coroutine
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from pydantic import TypeAdapter

from muxtower.agents.account_login.models import AccountLoginInfo, LoginAttempt, LoginInput, LoginScreen
from muxtower.agents.account_login.service import AccountLogins
from muxtower.auth.deps import CurrentDevice
from muxtower.auth.routes import Audit
from muxtower.errors import Invalid
from muxtower.nodes.source import NodeSource


class LoginRoute(APIRoute):
    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handler = super().get_route_handler()

        async def redacted(request: Request) -> Response:
            try:
                response = await handler(request)
            except RequestValidationError:
                # FastAPI's validation response can echo the submitted code.
                raise Invalid("invalid account login request") from None
            response.headers["Cache-Control"] = "no-store"
            return response

        return redacted


router = APIRouter(prefix="/v1/accounts", tags=["accounts"], route_class=LoginRoute)


def _logins(request: Request) -> AccountLogins:
    service: AccountLogins = request.app.state.account_logins
    return service


def _nodes(request: Request) -> NodeSource:
    nodes: NodeSource = request.app.state.node_sessions
    return nodes


Logins = Annotated[AccountLogins, Depends(_logins)]
Nodes = Annotated[NodeSource, Depends(_nodes)]


@router.get("")
def accounts(device: CurrentDevice, logins: Logins, nodes: Nodes, node: str | None = None) -> list[AccountLoginInfo]:
    """Show configured accounts and their current local login check."""
    if node is not None:
        return TypeAdapter(list[AccountLoginInfo]).validate_python(nodes.account_login(node, "account_logins", {}))
    return logins.list()


@router.post("/{runtime}/{account}/login")
def start(
    runtime: str, account: str, device: CurrentDevice, logins: Logins, nodes: Nodes, audit: Audit,
    node: str | None = None,
) -> LoginAttempt:  # fmt: skip
    """Run the configured login command on its machine, or return the running attempt."""
    audit.record(device.name, "account_login")
    if node is not None:
        return LoginAttempt.model_validate(
            nodes.account_login(node, "start_account_login", {"runtime": runtime, "account": account})
        )
    return logins.start(runtime, account)


@router.get("/{runtime}/{account}/login/{attempt_id}")
def screen(
    runtime: str, account: str, attempt_id: str, device: CurrentDevice, logins: Logins, nodes: Nodes,
    node: str | None = None,
) -> LoginScreen:  # fmt: skip
    """Return the visible terminal or the final login check after cleanup."""
    if node is not None:
        return LoginScreen.model_validate(
            nodes.account_login(
                node,
                "account_login_screen",
                {"runtime": runtime, "account": account, "attempt_id": attempt_id},
            )
        )
    return logins.screen(runtime, account, attempt_id)


@router.post("/{runtime}/{account}/login/{attempt_id}/input", status_code=204)
def send(
    runtime: str, account: str, attempt_id: str, body: LoginInput, device: CurrentDevice, logins: Logins, nodes: Nodes,
    audit: Audit, node: str | None = None,
) -> None:  # fmt: skip
    """Paste one line into the running login command and press Enter."""
    code = body.text.get_secret_value()
    audit.record(device.name, "account_login_input", detail=f"text chars={len(code)}")
    if node is not None:
        nodes.account_login(
            node,
            "account_login_input",
            {
                "runtime": runtime,
                "account": account,
                "attempt_id": attempt_id,
                "text": code,
            },
        )
    else:
        logins.send(runtime, account, attempt_id, code)
