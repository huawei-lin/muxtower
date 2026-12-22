from fastapi import APIRouter, Request

from muxtower.auth.deps import CurrentDevice, OwnerDevice, is_cli
from muxtower.connection.classify import Arrival
from muxtower.connection.models import ConnectionPath, FunnelOff
from muxtower.connection.service import ConnectionService
from muxtower.net import ClientAddress

router = APIRouter(prefix="/v1/connection", tags=["connection"])


def _service(request: Request) -> ConnectionService:
    service: ConnectionService = request.app.state.connection
    return service


@router.get("")
def get_connection(request: Request, device: CurrentDevice) -> ConnectionPath:
    """How this very request reached the daemon, to show. Display only: it rests partly on headers anyone could
    have written, and the daemon decides nothing by it."""
    addresses: ClientAddress = request.app.state.client_address
    server = request.scope.get("server")
    arrival = Arrival(
        peer=addresses.peer(request),
        client=addresses.of(request),
        local=str(server[0]) if server else None,
        headers=frozenset(request.headers.keys()),
    )
    return _service(request).describe(arrival, owner=not is_cli(device))


@router.post("/funnel/off", status_code=202)
def turn_funnel_off(body: FunnelOff, request: Request, device: OwnerDevice) -> None:
    """Takes this daemon off the internet where Tailscale Funnel put it there; its tailnet address stays. Runs after
    this answer (which may travel that way): `turn_off` and `tailnet` in GET say how it went. 409 when Tailscale's
    state no longer has it so, when it cannot be done without touching something else, or while one runs."""
    _service(request).turn_funnel_off(body.url, device.name)
