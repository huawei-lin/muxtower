"""Triggers (`models.py`): kept and edited by the owner's devices; fired by their secret (a webhook) or by
the owner's own scripts through `muxtower trigger` (a device's token, this machine's CLI). Kept on the hub: on
a node, the list and `muxtower trigger` are asked of it (`answer`, through `nodes/asked.py`)."""

import asyncio
import json
from dataclasses import dataclass
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, Request

from muxtower.auth.deps import CurrentDevice, get_token_service, require_device
from muxtower.auth.routes import Audit
from muxtower.auth.service import TokenService
from muxtower.errors import Conflict, Invalid, NotFound
from muxtower.infra.audit import AuditLog
from muxtower.mcp.caller import parse_session_token
from muxtower.nodes.source import SEPARATOR
from muxtower.teams.service import TeamService
from muxtower.triggers.models import (
    ANSWER_SECONDS,
    MAX_BODY,
    SECRET_HEADER,
    ApproveTrigger,
    FireByName,
    Firing,
    TestFire,
    Trigger,
    TriggerCreated,
    TriggerPatch,
    TriggerSecret,
    TriggerSpec,
)  # fmt: skip
from muxtower.triggers.modes import StartMode
from muxtower.triggers.service import TriggerService
from muxtower.triggers.store import TriggerStore
from muxtower.triggers.tools import may_fire

router = APIRouter(prefix="/v1", tags=["triggers"])


def _store(request: Request) -> TriggerStore:
    store: TriggerStore = request.app.state.triggers
    return store


def _service(request: Request) -> TriggerService:
    service: TriggerService = request.app.state.trigger_service
    return service


# On the hub, a node's request takes this long at most: a start may wait on another machine.
HUB_ASK_SECONDS = ANSWER_SECONDS


def _hubs(request: Request, params: dict[str, Any]) -> Any:
    """The hub's answer when this daemon is a node; None when it keeps the triggers itself."""
    return request.app.state.hub.ask("triggers", params, HUB_ASK_SECONDS)


def _size(payload: Any) -> int:
    """Its size in bytes, at most what an event may carry."""
    size = len(json.dumps(payload).encode())
    if size > MAX_BODY:
        raise Invalid(f"an event carries at most {MAX_BODY // 1024} KB")
    return size


def _fire_by_name(store: TriggerStore, service: TriggerService, body: FireByName) -> tuple[Trigger, Firing]:
    trigger = store.by_name(body.name)
    size = _size(body.payload)
    return trigger, service.fire(trigger, body.payload, body.key, "cli", size)


def answer(
    store: TriggerStore, service: TriggerService, audit: AuditLog, params: dict[str, Any], node: str,
    teams: TeamService | None = None,
) -> Any:  # fmt: skip
    """A node's request (`nodes/asked.py`), as JSON: its list, or `muxtower trigger` run there."""
    op = params.get("op")
    if op == "list":
        return [t.model_dump(mode="json") for t in store.all()]
    if op == "start_modes":
        return [m.model_dump(mode="json") for m in _modes(service)]
    if op == "fire":
        body = FireByName.model_validate(params.get("body"))
        session = params.get("session")
        here = f"{node}{SEPARATOR}{session}" if isinstance(session, str) and session else None
        _fires(store.by_name(body.name), here, teams)
        trigger, firing = _fire_by_name(store, service, body)
        who = f"{node}: session {here}" if here else f"{node}: cli"
        audit.record(who, "trigger_fire", trigger.id, f"cli {firing.outcome}")
        return firing.model_dump(mode="json")
    raise Invalid(f"unknown triggers request {op}")


def _modes(service: TriggerService) -> list[StartMode]:
    return service.modes.all() if service.modes else []


@router.get("/triggers/start-modes")
def start_modes(request: Request, _: CurrentDevice) -> list[StartMode]:
    """The permission mode a start action's session runs in, per runtime (`triggers.start_mode`, held to the
    launch default unless agents may escalate); on a node: its hub's, where triggers fire."""
    answered = _hubs(request, {"op": "start_modes"})
    if answered is not None:
        return [StartMode.model_validate(m) for m in answered]
    return _modes(_service(request))


@router.get("/triggers")
def list_triggers(request: Request, _: CurrentDevice) -> list[Trigger]:
    """Every trigger (on a node: its hub's)."""
    answered = _hubs(request, {"op": "list"})
    if answered is not None:
        return [Trigger.model_validate(t) for t in answered]
    return _store(request).all()


@router.post("/triggers", status_code=201)
def create_trigger(body: TriggerSpec, request: Request, device: CurrentDevice, audit: Audit) -> TriggerCreated:
    """A new trigger, and its secret, shown this once. The owner's: approved as made."""
    trigger, secret = _store(request).create(body, approved_by=device.name)
    audit.record(device.name, "trigger_create", trigger.id, trigger.name)
    return TriggerCreated(trigger=trigger, secret=secret)


@router.get("/triggers/{trigger_id}")
def get_trigger(trigger_id: str, request: Request, _: CurrentDevice) -> Trigger:
    return _store(request).get(trigger_id)


@router.patch("/triggers/{trigger_id}")
def update_trigger(
    trigger_id: str, body: TriggerPatch, request: Request, device: CurrentDevice, audit: Audit
) -> Trigger:
    """The owner's change: an approved trigger stays approved (its approval now binds to this)."""
    trigger = _store(request).update(trigger_id, body, owner=True)
    audit.record(device.name, "trigger_update", trigger_id, trigger.name)
    return trigger


@router.post("/triggers/{trigger_id}/approve", responses={409: {"description": "it changed since the owner saw it"}})
def approve_trigger(
    trigger_id: str, body: ApproveTrigger, request: Request, device: CurrentDevice, audit: Audit
) -> Trigger:
    """The owner approves it as they saw it (`content`; changed since: 409, nothing approved). An agent's trigger
    fires only once approved. Only a device: never through MCP."""
    trigger = _store(request).decide(trigger_id, "approved", device.name, body.content)
    audit.record(device.name, "trigger_approve", trigger_id, trigger.name)
    return trigger


@router.post("/triggers/{trigger_id}/reject")
def reject_trigger(trigger_id: str, request: Request, device: CurrentDevice, audit: Audit) -> Trigger:
    """The owner says no: its firings are logged as not_approved, and nothing is delivered."""
    trigger = _store(request).decide(trigger_id, "rejected", device.name)
    audit.record(device.name, "trigger_reject", trigger_id, trigger.name)
    return trigger


@router.delete("/triggers/{trigger_id}", status_code=204)
def delete_trigger(trigger_id: str, request: Request, device: CurrentDevice, audit: Audit) -> None:
    _store(request).delete(trigger_id)
    audit.record(device.name, "trigger_delete", trigger_id, "")


@router.post("/triggers/{trigger_id}/secret")
def rotate_secret(trigger_id: str, request: Request, device: CurrentDevice, audit: Audit) -> TriggerSecret:
    """A new secret, shown this once; the old one no longer fires it."""
    secret = _store(request).rotate(trigger_id)
    audit.record(device.name, "trigger_secret", trigger_id, "rotated")
    return TriggerSecret(secret=secret)


@router.get("/triggers/{trigger_id}/firings")
def trigger_firings(trigger_id: str, request: Request, _: CurrentDevice) -> list[Firing]:
    """Its last firings, newest first, whatever became of each."""
    return _store(request).firings(trigger_id)


@router.post("/triggers/{trigger_id}/test")
def test_trigger(trigger_id: str, body: TestFire, request: Request, device: CurrentDevice, audit: Audit) -> Firing:
    """Fires it with a sample payload, through all its rules and its action (logged as a test)."""
    trigger = _store(request).get(trigger_id)
    size = _size(body.payload)
    firing = _service(request).fire(trigger, body.payload, body.key, "test", size)
    audit.record(device.name, "trigger_fire", trigger_id, f"test {firing.outcome}")
    return firing


@dataclass(frozen=True)
class Firer:
    actor: str  # as the audit says it
    session_id: str | None = None  # a session by its own token: it fires only its project's (`may_fire`)


def require_firer(request: Request, tokens: Annotated[TokenService, Depends(get_token_service)]) -> Firer:
    """Who fires one by name: a session by its own token (`MUXTOWER_MCP_TOKEN`, which `muxtower trigger` sends when
    set: an agent's watcher script needs no other), or a device's (the CLI's)."""
    scheme, _, presented = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() == "bearer" and (parsed := parse_session_token(presented)):
        if request.app.state.sessions.holds_token(*parsed):
            return Firer(f"session {parsed[0]}", parsed[0])
    return Firer(require_device(request, tokens).name)


def _fires(trigger: Trigger, session_id: str | None, teams: TeamService | None) -> None:
    if session_id is not None and (teams is None or not may_fire(trigger, session_id, teams.find)):
        raise Conflict(f"{trigger.name} is not a trigger of your project, nor one you made")


@router.post("/triggers/fire-by-name")
def fire_by_name(
    body: FireByName, request: Request, firer: Annotated[Firer, Depends(require_firer)], audit: Audit
) -> Firing:
    """`muxtower trigger <name>`: a script's, the owner's own or an agent's watcher (a session's own token, or this
    machine's CLI's): a session fires only one of its project's, or one it made (409). One an agent made fires
    nothing until the owner approved it. On a node, fired by its hub, which keeps the triggers."""
    asked = {"op": "fire", "body": body.model_dump(mode="json")}
    if firer.session_id is not None:
        asked["session"] = firer.session_id  # the hub decides for it (a hub from before this fires any)
    answered = _hubs(request, asked)
    if answered is not None:
        return Firing.model_validate(answered)
    trigger = _store(request).by_name(body.name)
    _fires(trigger, firer.session_id, request.app.state.teams)
    trigger, firing = _fire_by_name(_store(request), _service(request), body)
    audit.record(firer.actor, "trigger_fire", trigger.id, f"cli {firing.outcome}")
    return firing


async def _fire(request: Request, trigger_id: str, secret: str | None, key: str | None) -> Firing:
    store = _store(request)
    if not secret or not await asyncio.to_thread(store.secret_matches, trigger_id, secret):
        raise NotFound("no such trigger")  # a wrong secret is told nothing more
    raw = await request.body()
    if len(raw) > MAX_BODY:
        raise Invalid(f"an event carries at most {MAX_BODY // 1024} KB")
    payload: Any
    try:
        payload = json.loads(raw) if raw else None
    except ValueError:
        payload = raw.decode(errors="replace")  # plain text: taken as it is
    trigger = await asyncio.to_thread(store.get, trigger_id)
    # Off the event loop (as every database read): an action may take a while (a session started elsewhere).
    firing = await asyncio.to_thread(_service(request).fire, trigger, payload, key, "webhook", len(raw))
    audit = request.app.state.audit
    await asyncio.to_thread(audit.record, "webhook", "trigger_fire", trigger_id, f"webhook {firing.outcome}")
    return firing


@router.post(
    "/triggers/{trigger_id}/fire",
    responses={404: {"description": "no such trigger, or not its secret"}},
    openapi_extra={"requestBody": {"content": {"application/json": {"schema": {}}, "text/plain": {"schema": {}}}}},
)
async def fire(
    trigger_id: str,
    request: Request,
    secret: Annotated[str | None, Header(alias=SECRET_HEADER)] = None,
    key: str | None = None,
) -> Firing:
    """An event from outside (a webhook): JSON or text, at most 64 KB; `?key=` for its dedupe key. Fired by
    the trigger's secret (the header), never by a device's token."""
    return await _fire(request, trigger_id, secret, key)


@router.post(
    "/triggers/{trigger_id}/fire/{secret}", responses={404: {"description": "no such trigger, or not its secret"}}
)
async def fire_with_path_secret(trigger_id: str, secret: str, request: Request, key: str | None = None) -> Firing:
    """For a sender that cannot set a header: the secret in the path (it shows in proxy logs; prefer the
    header)."""
    return await _fire(request, trigger_id, secret, key)
