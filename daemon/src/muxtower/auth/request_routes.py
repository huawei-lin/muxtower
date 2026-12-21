"""Pairing by request (`auth/requests.py`). Two routes are public (make one, read its answer); the rest are a
paired device's own: never the muxtower command's token (an agent can read it), and no MCP tool. Every id, secret
and code travels in a JSON body, never in a path or query, so no access log holds one."""

from typing import Annotated

from fastapi import APIRouter, Depends, Request

from muxtower.auth.deps import CurrentDevice, is_cli
from muxtower.auth.ports import DeviceToken
from muxtower.auth.request_models import (
    PairRequestAllow,
    PairRequestCreate,
    PairRequestCreated,
    PairRequestDeny,
    PairRequestFind,
    PairRequestPoll,
    PairRequestStatus,
    PairRequestView,
)
from muxtower.auth.request_source import OwnAddresses, SourceKind, classify
from muxtower.auth.requests import PairRequests
from muxtower.errors import Conflict
from muxtower.infra.audit import AuditLog
from muxtower.net import ClientAddress

router = APIRouter(prefix="/v1/pair/requests", tags=["devices"])
NOT_THE_CLIS = "the muxtower command cannot see or decide a pairing request: a paired device does"


def get_requests(request: Request) -> PairRequests:
    service: PairRequests = request.app.state.pair_requests
    return service


Requests = Annotated[PairRequests, Depends(get_requests)]


def _device(device: DeviceToken) -> DeviceToken:
    if is_cli(device):  # 409: a valid token refused for its kind, never a 401 counted as guessing
        raise Conflict(NOT_THE_CLIS)
    return device


def _source(request: Request, requests: PairRequests) -> tuple[str, SourceKind]:
    addresses: ClientAddress = request.app.state.client_address
    client = addresses.of(request)
    if addresses.unforwarded(request):
        requests.warn(
            "unforwarded",
            "a pairing request came from a trusted proxy address (%s) with no X-Forwarded-For: if a reverse proxy "
            "on this machine passes requests on, make it set X-Forwarded-For, or every request looks made on this "
            "machine and shares one rate limit (docs/install.md)",
            client,
        )
    peer = addresses.peer(request)  # normalised, as the client is
    server = request.scope.get("server")
    local = str(server[0]) if server and client == peer else None  # the address its connection reached
    own: OwnAddresses = request.app.state.own_addresses
    return client, classify(client, own(), local)


@router.post("", status_code=201)
def create_pair_request(body: PairRequestCreate, request: Request, requests: Requests) -> PairRequestCreated:
    """Public: a device that is not paired asks to be. Nothing is pushed or listed: a paired device sees it only by
    scanning its QR (`id`, `approve_secret`) or typing its short code. 409 when nothing here could allow it."""
    client, kind = _source(request, requests)
    return requests.create(body.device_name, client, kind)


@router.post("/status")
def pair_request_status(body: PairRequestPoll, request: Request, requests: Requests) -> PairRequestStatus:
    """Public: the waiting device's poll (every 2 s). Once allowed, `targets` holds a one-time code per daemon, to
    claim at each (`POST /v1/pair/claim`). 404: gone (make a new one); 401: the wrong `waiter_key`."""
    client = request.app.state.client_address.of(request)
    return requests.status(body.id, body.waiter_key, client)


@router.post("/find")
def find_pair_request(body: PairRequestFind, device: CurrentDevice, requests: Requests) -> PairRequestView:
    """A paired device's view of a waiting request, by its QR or its short code; 404 when none waits so here (a
    device asks each daemon it has, never the address in a QR)."""
    return requests.find(body, _device(device).name)


@router.post("/allow")
def allow_pair_request(body: PairRequestAllow, request: Request, device: CurrentDevice,
                       requests: Requests) -> PairRequestView:  # fmt: skip
    """A paired device allows it: `targets` are its codes for its other daemons (`POST /v1/pair/codes` at each);
    this daemon adds its own. The owner is told on every device, with how to revoke it."""
    allowing = _device(device).name
    allowed = requests.allow(body.id, allowing, body.device_name, body.targets)
    audit: AuditLog = request.app.state.audit
    audit.record(allowing, "allowed pair request",
                 detail=f"{allowed.device_name!r} from {allowed.source} ({allowed.source_kind.value})")  # fmt: skip
    daemons = len(body.targets) + 1
    request.app.state.tell_owner(
        "A device was allowed to pair",
        f"{allowed.device_name!r} was allowed to pair with {daemons} daemon{'s' if daemons > 1 else ''} by {allowing}, "
        f"from {allowed.source} ({allowed.source_kind.value.replace('_', ' ')}). If that was not you, revoke it "
        "(Settings › Devices) on each daemon.",
    )
    return allowed


@router.post("/deny")
def deny_pair_request(body: PairRequestDeny, request: Request, device: CurrentDevice,
                      requests: Requests) -> PairRequestView:  # fmt: skip
    denying = _device(device).name
    denied = requests.deny(body.id)
    request.app.state.audit.record(
        denying, "denied pair request", detail=f"{denied.device_name!r} from {denied.source}"
    )
    return denied
