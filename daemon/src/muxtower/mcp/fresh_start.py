"""A teammate's Fresh start. The hub knows both projects, even for two sessions on one node."""

import time

from pydantic import BaseModel, Field

from muxtower.errors import Conflict, Invalid, box_taken
from muxtower.mcp.caller import CALLER
from muxtower.mcp.describe import NOT_THE_CONCIERGE
from muxtower.mcp.sender import head
from muxtower.runtimes.models import AgentState
from muxtower.sessions.fresh_start import UNDER_WAY
from muxtower.sessions.shell_prefix import BREAKS
from muxtower.teams.service import TeamService
from muxtower.teams.tasks import TEXT_CHARS, label

WAIT_SECONDS = 5.0
DRAFT = "its input box holds text: send or clear it first"


class FreshArgs(BaseModel):
    session_id: str
    prompt: str | None = Field(default=None, max_length=TEXT_CHARS)
    force: bool = False


def fresh_start(teams: TeamService, args: FreshArgs) -> str:
    caller = CALLER.get()
    sid = args.session_id
    directory = teams.directory
    if not caller.session_id or caller.session_id == directory.concierge_id:
        raise Invalid("only a teammate can start another session fresh")
    if sid == caller.session_id:
        raise Invalid("that is you")
    if sid == directory.concierge_id:
        raise Invalid(NOT_THE_CONCIERGE)
    deadline = None
    waiting_for_box = False
    while True:
        me, target = teams.find(caller.session_id), teams.find(sid)
        s = target.session
        if s.sleeping:
            raise Conflict("this session is sleeping")
        if s.interrupted_at or s.archived_at:
            raise Conflict("this session is interrupted" if s.interrupted_at else "this session is archived")
        if not me.project or "folder" in (me.project_source, target.project_source) or me.project != target.project:
            raise Invalid("fresh_start needs a teammate in your own project")
        if s.node and directory.older_fresh_start(s.node):
            raise Conflict(f"{s.node} runs an older muxtower: update it for teammate fresh starts")
        if not s.capabilities.fresh_start:
            raise Conflict(f"{s.runtime_label or s.runtime} cannot start fresh in this session")
        if s.fresh_start:
            raise Conflict(UNDER_WAY)
        if s.needs_attention or s.pending is not None:
            raise Conflict(f"{s.state.value}: it waits on a prompt")
        if deadline is not None and time.monotonic() >= deadline:
            if waiting_for_box and s.state == AgentState.IDLE:
                raise Conflict(DRAFT)
            raise Conflict(f"{s.state.value}: it did not become idle at an empty input box in time")
        prompt = ""
        if args.prompt and args.prompt.strip():
            headed = head(args.prompt.strip(), label(me, caller.actor))
            directory.refuse_unowned_text(s, headed)
            prompt = " ".join(BREAKS.sub(" ", headed).split())
        if s.state == AgentState.IDLE:
            try:
                directory.fresh_start(sid, False, prompt=prompt, sender=caller.session_id)
                return f"Clear command typed for {sid}. The handover follows when its new conversation is ready."
            except Conflict as exc:
                if deadline is None or not box_taken(exc):
                    raise
                waiting_for_box = True
        elif deadline is None:
            if not args.force or s.state != AgentState.BUSY:
                raise Conflict(f"{s.state.value}: fresh_start needs an idle teammate")
            if not s.node and directory.terminal.box_taken(sid):
                raise Conflict(DRAFT)
            directory.interrupt(sid)
            deadline = time.monotonic() + WAIT_SECONDS
        time.sleep(0.2)
