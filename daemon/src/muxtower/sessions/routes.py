import asyncio
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, Request, Response
from pydantic import BaseModel, Field

from muxtower.approval.models import ApprovalResult, Approve, Deny
from muxtower.auth.deps import CurrentDevice, is_cli
from muxtower.auth.routes import Audit
from muxtower.errors import Conflict, ConflictResponse, status_of
from muxtower.runtimes.models import RuntimeInfo
from muxtower.sessions.archiving import Archiver
from muxtower.sessions.directory import SessionDirectory
from muxtower.sessions.folders import FolderSuggestions
from muxtower.sessions.fork import ForkService
from muxtower.sessions.launcher import Launcher
from muxtower.sessions.login import LoginStart, start_claude_login
from muxtower.sessions.models import (
    AutoRead,
    Conversation,
    CreateSession,
    DetectedFolder,
    ForkSession,
    FreshStartMessage,
    HideSession,
    InterruptResult,
    MarkRead,
    PinSession,
    Placement,
    ReconfigureSession,
    Session,
    SessionNotify,
    UpdateSession,
)
from muxtower.sessions.names import source_label
from muxtower.sessions.placement import Placements
from muxtower.sessions.reconfigure import ReconfigureService
from muxtower.sessions.service import SessionService
from muxtower.slash import routes as slash_routes
from muxtower.terminal.models import Resize, Screen, SendInput

router = APIRouter(prefix="/v1", tags=["sessions"])


def _sessions(request: Request) -> SessionService:
    service: SessionService = request.app.state.sessions
    return service


def _directory(request: Request) -> SessionDirectory:
    directory: SessionDirectory = request.app.state.directory
    return directory


def _placements(request: Request) -> Placements:
    placements: Placements = request.app.state.placements
    return placements


Sessions = Annotated[SessionService, Depends(_sessions)]
Directory = Annotated[SessionDirectory, Depends(_directory)]


def _archiver(request: Request) -> Archiver:
    archiver: Archiver = request.app.state.archiver
    return archiver


def _forker(request: Request) -> ForkService:
    forker: ForkService = request.app.state.forker
    return forker


def _reconfigurer(request: Request) -> ReconfigureService:
    reconfigurer: ReconfigureService = request.app.state.reconfigurer
    return reconfigurer


def _launcher(request: Request) -> Launcher:
    launcher: Launcher = request.app.state.launcher
    return launcher


PlacementsDep = Annotated[Placements, Depends(_placements)]
LauncherDep = Annotated[Launcher, Depends(_launcher)]
ArchiverDep = Annotated[Archiver, Depends(_archiver)]
ForkerDep = Annotated[ForkService, Depends(_forker)]
ReconfigurerDep = Annotated[ReconfigureService, Depends(_reconfigurer)]


@router.get("/runtimes")
def list_runtimes(_: CurrentDevice, launcher: LauncherDep) -> list[RuntimeInfo]:
    """What can be started here (a node's are in GET /v1/nodes)."""
    return launcher.runtimes()


@router.get("/folders")
async def list_folders(
    _: CurrentDevice, launcher: LauncherDep, prefix: str = "", node: str | None = None
) -> FolderSuggestions:
    """Matching directories on this daemon or one of its online nodes, for New session autocomplete."""
    return FolderSuggestions(folders=await asyncio.to_thread(launcher.list_folders, prefix, node))


@router.get("/sessions")
def list_sessions(_: CurrentDevice, directory: Directory) -> list[Session]:
    return directory.list()


@router.post("/sessions", status_code=201, responses={409: {"model": ConflictResponse}})
async def create_session(body: CreateSession, device: CurrentDevice, launcher: LauncherDep, audit: Audit) -> Session:
    if is_cli(device) and (body.node is not None or body.prompt):
        # `muxtower run` starts one here: its token (an agent can read it) starts none on a node. Here only, no node,
        # is the rule; `prompt` is refused too, but that is no guarantee: `run` passes the agent's arguments through,
        # and Claude Code takes a positional one as its first prompt. On this machine an agent runs commands anyway.
        raise Conflict("the muxtower command's token starts a session here only (no node, no prompt)")
    session = await asyncio.to_thread(launcher.create, body, remember_prefs=not is_cli(device))
    headless = " headless" if body.headless else ""
    detail = f"runtime={session.runtime} cwd={session.cwd}{headless}"
    await asyncio.to_thread(audit.record, device.name, "create", session.id, detail)
    return session


@router.post("/claude-login", status_code=201)
async def claude_login(request: Request, device: CurrentDevice, audit: Audit) -> LoginStart:
    """Starts `claude auth login` on this daemon's machine (`sessions/login.py`): open `url`, sign in, and
    type the code the page gives into the session it returns."""
    started = await asyncio.to_thread(start_claude_login, request.app.state.sessions)
    await asyncio.to_thread(audit.record, device.name, "claude-login", started.session.id)
    return started


@router.get("/sessions/{session_id}")
def get_session(session_id: str, _: CurrentDevice, directory: Directory) -> Session:
    return directory.get(session_id)


@router.get("/sessions/{session_id}/conversation")
def get_conversation(
    session_id: str,
    _: CurrentDevice,
    directory: Directory,
    after: int = 0,
    limit: int = 100,
    around: int | None = None,
    before: int | None = None,
) -> Conversation:
    """Structured conversation items after `after` (0 = the latest `limit`); `around`: from that item on,
    read where it is however far back (a search's hit, `/v1/search`); `before`: the latest `limit` before that
    item, numbered as the latest are (what comes before them: none left, none). Only for sessions whose
    capabilities include `conversation`; others have a screen instead."""
    return directory.conversation(session_id, after, max(1, min(limit, 400)), around, before)


@router.patch("/sessions/{session_id}")
def update_session(
    session_id: str, body: UpdateSession, device: CurrentDevice, directory: Directory, audit: Audit
) -> Session:
    session = directory.update(session_id, body)
    audit.record(device.name, "update", session_id, body.model_dump_json(exclude_none=True))
    return session


@router.post("/sessions/{session_id}/read", status_code=204)
def mark_read(session_id: str, body: MarkRead, request: Request, _: CurrentDevice, directory: Directory) -> None:
    """A client looks at the session (sent on opening and every few seconds while open), or the owner marks
    it unread to come back to."""
    directory.mark_read(session_id, body.read)
    request.app.state.bus.publish("sessions", None)


@router.post("/sessions/{session_id}/hide", status_code=204)
def hide_session(session_id: str, body: HideSession, request: Request, _: CurrentDevice, directory: Directory) -> None:
    """Hide it from the lists (`{"hidden": false}` shows it again); the same on every device."""
    directory.hide(session_id, body.hidden)
    request.app.state.bus.publish("sessions", None)


@router.post("/sessions/{session_id}/pin", status_code=204)
def pin_session(session_id: str, body: PinSession, request: Request, _: CurrentDevice, directory: Directory) -> None:
    """Pin it above the others in the lists (`{"pinned": false}` unpins it); the same on every device."""
    directory.pin(session_id, body.pinned)
    request.app.state.bus.publish("sessions", None)


@router.put("/sessions/{session_id}/notify")
def set_notify(
    session_id: str, body: SessionNotify, request: Request, _: CurrentDevice, directory: Directory
) -> Session:
    """Which push notifications it sends: all, only when it needs the owner, or none; the same on every
    device."""
    session = directory.set_notify(session_id, body.level)
    request.app.state.bus.publish("sessions", None)
    return session


@router.put("/sessions/{session_id}/auto-read")
def set_auto_read(session_id: str, body: AutoRead, request: Request, _: CurrentDevice, directory: Directory) -> Session:
    """Mark its finished turns read as they end (for a chatty worker), or stop; the same on every device.
    What needs the owner (a prompt, a question, a plan) still shows."""
    session = directory.set_auto_read(session_id, body.auto_read)
    request.app.state.bus.publish("sessions", None)
    return session


@router.put("/sessions/{session_id}/placement")
def place_session(
    session_id: str, body: Placement, request: Request, _: CurrentDevice, placements: PlacementsDep
) -> Session:
    """Where it runs, for a session whose source does not say (`capabilities.place`); empty fields clear."""
    session = placements.place(session_id, body)
    request.app.state.bus.publish("sessions", None)
    return session


@router.post("/sessions/{session_id}/placement/detect")
async def detect_placement(session_id: str, _: CurrentDevice, placements: PlacementsDep) -> DetectedFolder:
    """Reads the session's whole log for the folder its tool calls ran in: a suggestion to place it there
    (PUT /placement), nothing is kept."""
    return DetectedFolder(folder=await asyncio.to_thread(placements.detect, session_id))


@router.delete("/sessions/{session_id}", status_code=204)
async def terminate_session(
    session_id: str, request: Request, device: CurrentDevice, directory: Directory, archiver: ArchiverDep,
    audit: Audit,
) -> None:  # fmt: skip
    """An archived session: deleted from the archive (muxtower's copy; the agent's own transcript is not
    touched). One a restart interrupted, or a live one muxtower started (`capabilities.terminate`): archived
    (ended, its history kept: nothing ends without it), as POST /archive does; any other is never ended this
    way (409): POST /archive says what ending it means."""

    def end() -> None:  # the database, tmux: never on the event loop
        session = directory.get(session_id)
        if session.archived_at:
            directory.terminate(session_id)
            audit.record(device.name, "delete", session_id)
        elif not session.capabilities.terminate and not session.pane_stopped:
            raise Conflict("this session was not started by muxtower: archive it (POST /archive) to end it")
        else:
            archiver.archive(session_id)
            audit.record(device.name, "archive", session_id)

    await asyncio.to_thread(end)
    request.app.state.bus.publish("sessions", None)


@router.post("/sessions/{session_id}/fork", status_code=201, responses={409: {"model": ConflictResponse}})
async def fork_session(
    session_id: str,
    request: Request,
    device: CurrentDevice,
    forker: ForkerDep,
    audit: Audit,
    body: ForkSession | None = None,
) -> Session:
    """Creates a new independent session branched from this session's conversation (`capabilities.fork`),
    leaving the original session untouched."""
    created = await asyncio.to_thread(forker.fork, session_id, body)
    detail = f"from={session_id} runtime={created.runtime} cwd={created.cwd}"
    await asyncio.to_thread(audit.record, device.name, "fork", created.id, detail)
    request.app.state.bus.publish("sessions", None)
    return created


@router.post("/sessions/{session_id}/reconfigure", responses={409: {"model": ConflictResponse}})
async def reconfigure_session(
    session_id: str,
    body: ReconfigureSession,
    request: Request,
    device: CurrentDevice,
    reconfigurer: ReconfigurerDep,
    audit: Audit,
) -> Session:
    """Applies new launch options (permission mode, model, effort, extra args) to a session, restarting it in
    place while resuming its conversation (`capabilities.reconfigure`)."""
    updated = await asyncio.to_thread(reconfigurer.reconfigure, session_id, body)
    detail = body.model_dump_json(exclude_none=True)
    await asyncio.to_thread(audit.record, device.name, "reconfigure", session_id, detail)
    request.app.state.bus.publish("sessions", None)
    return updated


@router.post("/sessions/{session_id}/archive", status_code=204)
async def archive_session(
    session_id: str, request: Request, device: CurrentDevice, archiver: ArchiverDep, audit: Audit
) -> None:
    """Ends the session (closes its tmux pane, archives it on Remote Control) and keeps its conversation
    to read under `archived_at` (`capabilities.archive`)."""
    await asyncio.to_thread(archiver.archive, session_id)
    await asyncio.to_thread(audit.record, device.name, "archive", session_id)
    request.app.state.bus.publish("sessions", None)


@router.get(
    "/sessions/{session_id}/image",
    response_class=Response,
    responses={200: {"content": {"image/*": {}}, "description": "the image file"}},
)
def get_image(session_id: str, path: str, _: CurrentDevice, directory: Directory) -> Response:
    """An image the session's conversation shows (`ConversationItem.images`), from the machine it runs on.
    No other file: 404 for a path the conversation does not show, 409 when the session runs elsewhere."""
    image = directory.image(session_id, path)
    headers = {"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"}
    return Response(image.data, media_type=image.media_type, headers=headers)


@router.get("/sessions/{session_id}/screen")
def get_screen(session_id: str, _: CurrentDevice, directory: Directory, history: int = 200) -> Screen:
    return directory.screen(session_id, history)


@router.post(
    "/sessions/{session_id}/input",
    status_code=204,
    responses={202: {"description": "held for a dialog; see held_inputs on the session"}},
)
def send_input(
    session_id: str,
    body: SendInput,
    request: Request,
    device: CurrentDevice,
    directory: Directory,
    audit: Audit,
    after: BackgroundTasks,
) -> Response:
    """The owner's message (or key) from a device. A message sent that is a slash command is counted for its
    session's runtime, on the hub (`slash/`), once this has answered; agents' and teams' sends never come here."""
    # The typed text itself is never logged.
    what = f"key={body.key}" if body.key else f"text chars={len(body.text or '')} enter={body.enter}"
    try:
        held = directory.send_or_hold(session_id, body)
    except Exception as error:
        # Kept too: a send that failed leaves a trace where the daemon's own log may not be kept.
        audit.record(device.name, "input failed", session_id, f"status={status_of(error)} {what}")
        raise
    audit.record(device.name, "input", session_id, what + (" held" if held else ""))
    if body.text and body.enter and not held and (session := directory.find(session_id)) is not None:
        after.add_task(slash_routes.record, request, session.runtime, body.text)
    return Response(status_code=202 if held else 204)


@router.post("/sessions/{session_id}/held-inputs/{input_id}/type-now", status_code=204)
def type_held_input(session_id: str, input_id: str, device: CurrentDevice, directory: Directory, audit: Audit) -> None:
    directory.resolve_held(session_id, input_id, type_now=True)
    audit.record(device.name, "typed held input", session_id)


@router.delete("/sessions/{session_id}/held-inputs/{input_id}", status_code=204)
def cancel_held_input(
    session_id: str, input_id: str, device: CurrentDevice, directory: Directory, audit: Audit
) -> None:
    directory.resolve_held(session_id, input_id, type_now=False)
    audit.record(device.name, "cancelled held input", session_id)


class AcceptSuggestion(BaseModel):
    text: str = Field(description="the suggestion as the session showed it (`Session.suggestion`)")


@router.post(
    "/sessions/{session_id}/suggestion",
    status_code=204,
    responses={409: {"description": "no longer that suggestion, its input not empty, or a dialog up"}},
)
def accept_suggestion(
    session_id: str, body: AcceptSuggestion, device: CurrentDevice, directory: Directory, audit: Audit
) -> None:
    """Send the prompt the agent suggests in its empty input line, as it is (Claude Code: → then Enter),
    after reading its screen again."""
    directory.accept_suggestion(session_id, body.text)
    audit.record(device.name, "input", session_id, f"suggestion chars={len(body.text)}")


@router.post(
    "/sessions/{session_id}/send-now",
    status_code=204,
    responses={409: {"description": "not working, nothing queued, text typed in its input box, or no such keys"}},
)
def send_now(session_id: str, device: CurrentDevice, directory: Directory, audit: Audit) -> None:
    """Send every message waiting in the agent's queue in at once (Claude Code: ctrl+x ctrl+s), after reading its
    screen again. A reply being written stops there; a running command goes on in the background."""
    directory.send_now(session_id)
    audit.record(device.name, "input", session_id, "send queued now")


@router.post(
    "/sessions/{session_id}/unsent/{unsent_id}/send",
    status_code=204,
    responses={404: {"description": "no such message waits"}, 409: {"description": "its input box changed"}},
)
def send_unsent(session_id: str, unsent_id: str, device: CurrentDevice, directory: Directory, audit: Audit) -> None:
    """Press Enter alone for a message typed but not sent (`Session.unsent`), after reading its input box again:
    only while the box still holds exactly that message (409 otherwise). Its sending is then checked again."""
    directory.resolve_unsent(session_id, unsent_id, send=True)
    audit.record(device.name, "input", session_id, "enter for unsent message")


@router.delete("/sessions/{session_id}/unsent/{unsent_id}", status_code=204)
def dismiss_unsent(session_id: str, unsent_id: str, device: CurrentDevice, directory: Directory, audit: Audit) -> None:
    """Let a message typed but not sent be: it stays in the input box, no longer reported."""
    directory.resolve_unsent(session_id, unsent_id, send=False)
    audit.record(device.name, "dismissed unsent message", session_id)


@router.post("/sessions/{session_id}/resize", status_code=204)
def resize(session_id: str, body: Resize, _: CurrentDevice, directory: Directory) -> None:
    directory.resize(session_id, body)


@router.post("/sessions/{session_id}/resize/release", status_code=204)
def release_size(session_id: str, _: CurrentDevice, directory: Directory) -> None:
    directory.release_size(session_id)


@router.post("/sessions/{session_id}/approve")
def approve(
    session_id: str, body: Approve, device: CurrentDevice, directory: Directory, audit: Audit
) -> ApprovalResult:
    result = directory.approve(session_id, body.option, body.answers, body.expected)
    audit.record(device.name, "approve", session_id, f"state={result.state} option={result.option}")
    return result


@router.post("/sessions/{session_id}/interrupt")
def interrupt(session_id: str, device: CurrentDevice, directory: Directory, audit: Audit) -> InterruptResult:
    """Stops what it is doing: its source's own way, else the steps its runtime's TOML says (Escape). Idempotent:
    a session with nothing running answers its state and is sent nothing. 409 when it cannot be interrupted."""
    state = directory.interrupt(session_id)
    audit.record(device.name, "interrupt", session_id, f"state={state}")
    return InterruptResult(session_id=session_id, state=state)


@router.get("/sessions/{session_id}/fresh-start", responses={409: {"model": ConflictResponse}})
def fresh_start_preview(session_id: str, _: CurrentDevice, directory: Directory) -> FreshStartMessage:
    """What a fresh start would tell it once its conversation is empty, exactly as it would be sent; 409 (why) when
    it cannot start fresh now (at work, a prompt up, text in its input box, one under way)."""
    return directory.fresh_start(session_id, check_only=True)


@router.post("/sessions/{session_id}/fresh-start", status_code=202, responses={409: {"model": ConflictResponse}})
def fresh_start(session_id: str, device: CurrentDevice, directory: Directory, audit: Audit) -> FreshStartMessage:
    """Starts its agent on an empty conversation in place: its runtime's clear command typed now, then (once that
    took effect and it is idle) the handover returned here. `Session.fresh_start` says how far it got; a push says
    if it failed. The owner's action only: no MCP tool does it."""
    said = directory.fresh_start(session_id, check_only=False)
    audit.record(device.name, "fresh_start", session_id)  # never what it is told
    return said


@router.post("/sessions/{session_id}/deny")
def deny(
    session_id: str, device: CurrentDevice, directory: Directory, audit: Audit, body: Deny | None = None
) -> ApprovalResult:
    result = directory.deny(session_id, body.expected if body else None)
    audit.record(device.name, "deny", session_id, f"state={result.state}")
    return result


class SessionName(BaseModel):
    name: str
    source: str = Field(
        description="where it came from: muxtower | agent (its agent's own title) | set in agent (the owner, in "
        "the agent) | remote control; an older node's may say claude, set in claude or codex"
    )
    source_label: str = Field(default="", description="what to show for `source`, its agent named by its runtime label")
    last_seen: datetime


@router.get("/sessions/{session_id}/names")
def session_names(session_id: str, _: CurrentDevice, directory: Directory) -> list[SessionName]:
    """Other names it went by, latest first (at most 10, not the one it has): offered when renaming it."""
    names = directory.names(session_id)
    label = directory.get(session_id).runtime_label
    return [
        SessionName(name=n.name, source=n.source, source_label=source_label(n.source, label), last_seen=n.last_seen)
        for n in names
    ]
