from collections.abc import Callable
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from muxtower.auth.confirm import CliAction, CliConfirmation, CliConfirmations
from muxtower.auth.deps import CurrentDevice, get_token_service, is_cli
from muxtower.auth.latch import PairingLatch, locked_out
from muxtower.auth.models import ClaimRequest, ClaimResult, Device, PairCode
from muxtower.auth.pairing import PairingService, new_code
from muxtower.auth.ports import CLI_TOKEN_NAME, DeviceToken
from muxtower.auth.service import TokenService
from muxtower.errors import Conflict, NotFound
from muxtower.infra.audit import AuditLog

router = APIRouter(prefix="/v1", tags=["devices"])


def get_pairing(request: Request) -> PairingService:
    service: PairingService = request.app.state.pairing
    return service


def get_audit(request: Request) -> AuditLog:
    audit: AuditLog = request.app.state.audit
    return audit


Pairing = Annotated[PairingService, Depends(get_pairing)]
Tokens = Annotated[TokenService, Depends(get_token_service)]
Audit = Annotated[AuditLog, Depends(get_audit)]


# The command's asks (202: it waits for a device's confirmation; 409: no device is left to confirm it).
ASKS: dict[int | str, dict[str, Any]] = {
    202: {"model": CliConfirmation, "description": "the muxtower command's: it waits for a device's confirmation"},
    409: {"description": "the muxtower command's, and no paired device is left to confirm it"},
}


def confirms(tokens: TokenService) -> int:
    """How many devices could confirm what the command asks: paired ones, and the shared token's."""
    return len(tokens.list()) + (1 if "shared" in tokens.extra else 0)


def waits(request: Request, device: DeviceToken, action: CliAction, what: str, do: Callable[[], object],
          code: str | None = None) -> JSONResponse | None:  # fmt: skip
    """The command's token, once a device was ever paired here (`auth/latch.py`): asked of the owner, 202 with how
    to follow it; None: go on now (a device's own call, or no device was ever paired)."""
    latch: PairingLatch = request.app.state.pairing_latch
    if not is_cli(device) or not latch.closed:
        return None
    if not confirms(request.app.state.tokens):
        raise Conflict(locked_out(latch.path))
    confirmations: CliConfirmations = request.app.state.cli_confirmations
    asked = confirmations.ask(action, what, do, code)
    request.app.state.audit.record(device.name, f"asked {action.value}", detail=f"confirmation {asked.id}")
    return JSONResponse(asked.model_dump(mode="json"), status_code=202)


@router.post("/pair/codes", response_model=PairCode, responses=ASKS)
def create_pair_code(request: Request, device: CurrentDevice, pairing: Pairing, audit: Audit) -> Any:
    """A paired device (or the CLI) asks for a one-time code to hand to a new device. The command's waits for a
    device's confirmation (202): the code it shows works once allowed. So many a minute and an hour per token (429)."""
    pairing.take_code(device.name)  # before `waits`: the command's ask makes a Todo item and a push
    code = new_code()

    def make() -> None:
        pairing.create_code(device.name, code)
        audit.record(device.name, "pair-code", detail="confirmed on a device")

    # The code is in the 202 to the command that asked, and on a device's read; never in the Inbox, a push, or a
    # read with the command's token: an agent polling could claim it the moment the owner allows it.
    what = "make a pairing code (the app shows it, to match the terminal's)"
    if (asked := waits(request, device, CliAction.PAIR_CODE, what, make, code)) is not None:
        return asked
    audit.record(device.name, "pair-code")
    return pairing.create_code(device.name)


@router.post("/pair/claim")
def claim_pair_code(body: ClaimRequest, request: Request, pairing: Pairing, audit: Audit) -> ClaimResult:
    """Public: redeems a one-time code for this device's own token."""
    result, made_by = pairing.claim(body.code, body.device_name, request.app.state.client_address.of(request))
    audit.record(result.device_name, "paired", detail="via CLI" if made_by == CLI_TOKEN_NAME else None)
    latch: PairingLatch = request.app.state.pairing_latch
    if not latch.closed:  # the first device: told once that it was paired without a confirmation
        latch.close()
        request.app.state.tell_owner(
            "Paired without a confirmation", latch.first_pairing(result.device_name, datetime.now(UTC))
        )
    return result


def _shown(confirmation: CliConfirmation, device: DeviceToken) -> CliConfirmation:
    """A pairing code's own code for a device only: the command's token (an agent can read it) never reads it."""
    return confirmation.model_copy(update={"code": None}) if is_cli(device) else confirmation


@router.get("/confirmations")
def list_confirmations(request: Request, device: CurrentDevice) -> list[CliConfirmation]:
    """What the muxtower command asks that waits for a device's confirmation, oldest first (`code`: a device's)."""
    confirmations: CliConfirmations = request.app.state.cli_confirmations
    return [_shown(c, device) for c in confirmations.pending()]


@router.get("/confirmations/{confirmation_id}")
def get_confirmation(confirmation_id: str, request: Request, device: CurrentDevice) -> CliConfirmation:
    """How one went: the command reads it while it waits (its `state`; `code` only for a device)."""
    confirmations: CliConfirmations = request.app.state.cli_confirmations
    return _shown(confirmations.get(confirmation_id), device)


def _decide(request: Request, device: DeviceToken, confirmation_id: str, allow: bool) -> CliConfirmation:
    if is_cli(device):  # never the command's own (it is not in `CLI_WRITES` either)
        raise Conflict("the muxtower command cannot confirm what it asks: a device does")
    confirmations: CliConfirmations = request.app.state.cli_confirmations
    decided = confirmations.decide(confirmation_id, allow)
    request.app.state.audit.record(device.name, "allowed" if allow else "denied", detail=f"confirmation {decided.id}"
                                   f" {decided.action.value}: {decided.state.value}")  # fmt: skip
    return decided


@router.post("/confirmations/{confirmation_id}/allow")
def allow_confirmation(confirmation_id: str, request: Request, device: CurrentDevice) -> CliConfirmation:
    """The owner allows it, from a device: done now (`state` allowed, or failed with `error`)."""
    return _decide(request, device, confirmation_id, True)


@router.post("/confirmations/{confirmation_id}/deny")
def deny_confirmation(confirmation_id: str, request: Request, device: CurrentDevice) -> CliConfirmation:
    return _decide(request, device, confirmation_id, False)


@router.get("/devices")
def list_devices(device: CurrentDevice, tokens: Tokens) -> list[Device]:
    return [
        Device(name=t.name, created_at=t.created_at, last_used_at=t.last_used_at, current=t.name == device.name)
        for t in tokens.list()
    ]


@router.delete("/devices/{name}", status_code=204, response_model=None, responses=ASKS)
def revoke_device(name: str, request: Request, device: CurrentDevice, tokens: Tokens, audit: Audit) -> Any:
    """Revokes a device here and on the nodes. The command's waits for a device's confirmation (202)."""
    if not tokens.exists(name):
        raise NotFound(f"no device named {name!r}")

    def revoke() -> None:
        if not tokens.revoke(name):
            raise NotFound(f"no device named {name!r}")
        audit.record(device.name, "revoke-device", detail=name)
        request.app.state.direct.revoke(name)  # its tokens on the nodes too (`nodes/direct.py`)

    if (asked := waits(request, device, CliAction.REVOKE_DEVICE, f"revoke the device {name!r}", revoke)) is not None:
        return asked
    revoke()
    return None
