import asyncio

from fastapi import APIRouter, Request

from muxtower.auth.deps import CurrentDevice
from muxtower.continuing.models import Continuation, ContinueRequest, RestoreContinued, RestoredContinued
from muxtower.continuing.service import Continuer
from muxtower.errors import ConflictResponse

router = APIRouter(prefix="/v1", tags=["sessions"])


def _continuer(request: Request) -> Continuer:
    service: Continuer = request.app.state.continuer
    return service


@router.get("/sessions/{session_id}/continue")
async def continue_check(session_id: str, request: Request, _: CurrentDevice) -> Continuation:
    """Whether this Remote Control session (the Claude app's, claude.ai's) can be continued in a terminal, and
    if not why (`blocked`); while it is, how far it got (`closing`, `starting`), and how it ended (`done`,
    `failed`)."""
    return await asyncio.to_thread(_continuer(request).check, session_id)


@router.post("/sessions/{session_id}/continue", responses={409: {"model": ConflictResponse}})
async def continue_in_terminal(
    session_id: str, request: Request, device: CurrentDevice, body: ContinueRequest | None = None
) -> Continuation:
    """Continue in terminal: archives it on the Claude account (the desktop app lets go of it), reads that back,
    then resumes its conversation in a muxtower pane on the machine it ran on, in its folder; the Remote Control
    entry becomes that pane session (`session_id`), with its name, project, role, note, chips and read state.
    Nothing is archived unless its start passed every check on that machine first, and it is kept under Archived
    until it runs (a start that fails leaves it there, with why and a Retry). Nothing is started unless it was
    closed there. While the Claude app has it open, it is refused unless `wait_for_app`. A second call while it
    runs, or after, does nothing again; after a pane that did not start (`failed`, `retry`), it starts the pane
    again. 409: it cannot be continued (said why), and nothing was done."""
    service = _continuer(request)
    wait = body.wait_for_app if body else False
    result = await asyncio.to_thread(service.run, session_id, device.name, wait)
    request.app.state.bus.publish("sessions", None)
    return result


@router.post("/continued/restore")
async def restore_continued(body: RestoreContinued, request: Request, device: CurrentDevice) -> RestoredContinued:
    """Owner-run, once (`muxtower restore-continued`): sessions an earlier Continue in terminal closed on the
    Claude account but did not start, before muxtower kept them, kept under Archived again (read back from Remote
    Control), each with a Retry. Nothing else changes; one active on Remote Control again is left as it is."""
    service = _continuer(request)
    restored = await asyncio.to_thread(service.restore, body.remote_id, device.name)
    request.app.state.bus.publish("sessions", None)
    return RestoredContinued(session_ids=restored)
