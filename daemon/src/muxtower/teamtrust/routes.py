"""Team trust over the API and the node link: the owner's per-project switch (on unless turned off), kept on the
hub (a node asks it), and what a node asks of its hub for its own sessions (`answer`, from `nodes/asked.py`): a
session's team folders, and that it trusted one (the hub tells the owner)."""

from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from muxtower.auth.deps import CurrentDevice
from muxtower.errors import Invalid
from muxtower.nodes.source import SEPARATOR
from muxtower.teamtrust.marks import TeamMarks

router = APIRouter(prefix="/v1", tags=["teams"])


class TeamTrustSwitch(BaseModel):
    enabled: bool = Field(
        description="muxtower answers a session's workspace trust dialog for the owner when the folder is in the "
        "project's own repository and runs nothing the team's folder does not (on unless turned off)"
    )


def answer(marks: TeamMarks | None, publish: Callable[[str, Any], None], params: dict[str, Any], node: str) -> Any:
    """A team-trust request, as JSON: a device's here (`node` empty), or one a node passed on for its sessions."""
    if marks is None:
        raise Invalid("unknown method team_trust")
    op = params.get("op")
    if op in ("folders", "trusted"):
        local = str(params.get("session_id") or "")
        if not node or not local or SEPARATOR in local:
            raise Invalid("a node asks about one of its own sessions")
        session_id = f"{node}{SEPARATOR}{local}"
        if op == "folders":
            return marks.answer(session_id)
        publish(f"team_trusted:{session_id}", {"folder": str(params.get("folder") or ""),
                                                "project": str(params.get("project") or "")})  # fmt: skip
        return {}
    project = str(params.get("project") or "")
    if not project:
        raise Invalid("a project is needed")
    if op == "get":
        return {"enabled": marks.store.enabled(project)}
    if op == "put":
        marks.store.set_enabled(project, TeamTrustSwitch.model_validate(params.get("body")).enabled)
        return {"enabled": marks.store.enabled(project)}
    raise Invalid(f"unknown team_trust request {op}")


def _do(request: Request, op: str, **params: Any) -> Any:
    answered = request.app.state.hub.ask("team_trust", {"op": op, **params})
    if answered is not None:
        return answered
    return answer(request.app.state.team_marks, request.app.state.bus.publish, {"op": op, **params}, "")


@router.get("/projects/{project:path}/team-trust")
def get_team_trust(project: str, request: Request, _: CurrentDevice) -> TeamTrustSwitch:
    """Whether muxtower trusts the project's own folders for the owner (`teamtrust/`)."""
    return TeamTrustSwitch.model_validate(_do(request, "get", project=project))


@router.put("/projects/{project:path}/team-trust")
def put_team_trust(project: str, body: TeamTrustSwitch, request: Request, device: CurrentDevice) -> TeamTrustSwitch:
    """Turns team trust on or off for a project."""
    found = TeamTrustSwitch.model_validate(_do(request, "put", project=project, body=body.model_dump()))
    request.app.state.audit.record(
        device.name, "team-trust-switch", detail=f"project={project} enabled={found.enabled}"
    )
    return found
