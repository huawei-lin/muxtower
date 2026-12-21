from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from muxtower.auth.deps import CurrentDevice
from muxtower.auth.routes import Audit
from muxtower.errors import Conflict, ConflictCode, ConflictDetail, ConflictResponse, RecoveryConflict, RecoveryFailure
from muxtower.recovery.service import RecoveryService
from muxtower.sessions.models import Session

router = APIRouter(prefix="/v1", tags=["recovery"])


class Recovery(BaseModel):
    mode: str = Field(description="ask | auto | off (`[recovery] mode`)")
    sessions: list[Session] = Field(
        description="interrupted by a restart, here and on the nodes: to start again or remove"
    )


class Recover(BaseModel):
    session_ids: list[str] = Field(min_length=1, max_length=200)


@router.get("/recovery")
def interrupted(request: Request, _: CurrentDevice) -> Recovery:
    """The sessions a restart interrupted, waiting to be started again (POST) or removed (DELETE the session)."""
    state = request.app.state
    listed = [s for s in state.directory.list() if s.interrupted_at and not s.sleeping]
    return Recovery(mode=state.settings.recovery.mode, sessions=listed)


@router.post("/recovery", responses={409: {"model": ConflictResponse}})
def recover(body: Recover, request: Request, device: CurrentDevice, audit: Audit) -> list[Session]:
    """Starts them again, each in its folder with its options, resuming its conversation, under its own id.
    Nothing is sent to them."""
    service: RecoveryService = request.app.state.recovery
    started, failures = service.recover_many(body.session_ids)
    for session in started:
        audit.record(device.name, "recover", session.id)
    request.app.state.bus.publish("sessions", None)
    if failures:
        if len(set(body.session_ids)) == 1:
            raise failures[0][1]
        conflict = Conflict("Some sessions could not be restarted", code=ConflictCode.RECOVERY_INCOMPLETE)
        conflict.response.recovery = RecoveryConflict(
            started=[session.id for session in started],
            failures=[
                RecoveryFailure(
                    session_id=session_id,
                    error=error.response if isinstance(error, Conflict) else ConflictDetail(detail=str(error)),
                )
                for session_id, error in failures
            ],
        )
        raise conflict
    return started


class Resume(BaseModel):
    cwd: str | None = Field(
        default=None, description="another folder to start it in, when its own is gone (`resume_blocked.code` folder)"
    )


@router.post("/sessions/{session_id}/resume", responses={409: {"model": ConflictResponse}})
def resume(
    session_id: str, request: Request, device: CurrentDevice, audit: Audit, body: Resume | None = None
) -> Session:
    """Starts an archived session again on the machine it ran on, its conversation resumed, under its own id
    (its name, role, project, pins and notifications its own again); it leaves Archived. 409 says why not
    (`Session.resume_blocked`)."""
    started: Session = request.app.state.recovery.resume(session_id, body.cwd if body else None)
    audit.record(device.name, "resume", session_id)
    request.app.state.bus.publish("sessions", None)
    return started
