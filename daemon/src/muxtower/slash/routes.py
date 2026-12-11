"""GET /v1/slash-commands: the slash commands the owner sent to sessions of a runtime, to suggest again; DELETE one
to forget it. Recorded by the owner's own sends (`sessions/routes.py` send_input, `record`). Kept on the hub: on
a node, every call is asked of it (`answer`, through `nodes/asked.py`)."""

import logging
from typing import Any

from fastapi import APIRouter, Query, Request

from muxtower.auth.deps import CurrentDevice
from muxtower.auth.routes import Audit
from muxtower.errors import Invalid, NotFound, Unavailable
from muxtower.slash.models import SlashCommands
from muxtower.slash.service import SlashMemory

router = APIRouter(prefix="/v1", tags=["slash-commands"])
logger = logging.getLogger("muxtower.slash")


def answer(memory: SlashMemory | None, params: dict[str, Any]) -> Any:
    """A request about slash commands, as JSON: a device's here, or one a node passed on. Blocking."""
    if memory is None:
        raise Invalid("unknown method slash_commands")
    op, runtime = params.get("op"), str(params.get("runtime") or "")
    if op == "list":
        return memory.suggested(runtime).model_dump(mode="json")
    if op == "record":
        return {"recorded": memory.sent(runtime, str(params.get("text") or ""))}
    if op == "forget":
        return {"forgotten": memory.forget(runtime, str(params.get("command") or ""))}
    raise Invalid(f"unknown slash command request {op}")


def _do(request: Request, op: str, **params: Any) -> Any:
    answered = request.app.state.hub.ask("slash_commands", {"op": op, **params})
    if answered is not None:
        return answered
    return answer(request.app.state.slash_memory, {"op": op, **params})


def record(request: Request, runtime: str, text: str) -> None:
    """The owner sent `text` to a session of `runtime` from a device: kept if a slash command, on the hub. Never
    fails the send: a hub out of reach, or too old to keep them, misses this one."""
    try:
        _do(request, "record", runtime=runtime, text=text)
    except Unavailable as exc:  # the link to the hub down (NotSent), or a hub too old to keep them
        logger.debug("slash command not recorded: %s", exc)
    except Exception:  # noqa: BLE001 - a lost count is all it costs
        logger.warning("could not record a slash command", exc_info=True)


@router.get("/slash-commands")
def get_slash_commands(
    request: Request, _: CurrentDevice, runtime: str = Query(min_length=1, max_length=100)
) -> SlashCommands:
    """The slash commands the owner sent to sessions of `runtime` at least twice, the most used first (then the
    latest), each with its text to offer (an argument only once sent twice: `SlashCommand.text`); the same on
    every device (kept on the hub)."""
    return SlashCommands.model_validate(_do(request, "list", runtime=runtime))


@router.delete("/slash-commands/{runtime}/{command}", status_code=204, responses={404: {"description": "not kept"}})
def forget_slash_command(runtime: str, command: str, request: Request, device: CurrentDevice, audit: Audit) -> None:
    """Forgets one: it is no longer suggested, and counts from nothing if sent again."""
    if not _do(request, "forget", runtime=runtime, command=command).get("forgotten"):
        raise NotFound(f"no slash command {command!r} kept for {runtime}")
    audit.record(device.name, "forgot slash command", None, f"runtime={runtime}")
