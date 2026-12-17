"""The MCP tools an agent makes and keeps its own triggers with: `create_trigger` (for events from outside muxtower,
delivered to the agent itself as a task: its instruction, then the event's data; the owner may aim it elsewhere
before approving it, and teammates hand work over with send_task, never a trigger), `list_triggers` and
`change_trigger` (pause, resume, delete), each on the calling session's own triggers only, which it reaches by
its own MCP identity. A trigger an agent makes fires nothing until the owner approves it on a device (never
through MCP); no secret goes to the agent (its watcher fires it through `muxtower trigger`). On a node they are
asked of the hub, which keeps the triggers (`nodes/asked.py`)."""

import logging
from collections.abc import Callable
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

from muxtower.errors import Invalid, NotFound, Unavailable
from muxtower.infra.audit import AuditLog
from muxtower.mcp.caller import CALLER
from muxtower.mcp.team_tools import Forward
from muxtower.mcp.tool import Tool
from muxtower.teams.service import Member
from muxtower.teams.tasks import TaskService
from muxtower.triggers.framing import preview
from muxtower.triggers.models import (
    MAX_INSTRUCTION,
    NAME,
    Dedupe,
    DeliverAction,
    Origin,
    StartAction,
    Trigger,
    TriggerPatch,
    TriggerSpec,
)
from muxtower.triggers.store import TriggerStore

logger = logging.getLogger("muxtower.triggers")

DEDUPE_FIELD = "id"  # an agent's trigger drops an event whose `id` it took within a week
RATE_PER_HOUR = 60  # an agent's trigger: more events in an hour are logged as rate_limited (the owner may change it)
MAX_PENDING = 3  # an agent's triggers waiting for the owner's approval at once, per session
TEAMMATES = "to hand work to a teammate, use send_task"


def _project(m: Member) -> str | None:
    """Its project, or None for a session in no project (its "project" is only its folder's name, which two
    unrelated sessions on two machines may share)."""
    return m.project if m.project and m.project_source != "folder" else None


def may_fire(trigger: Trigger, session_id: str, find: Callable[[str], Member]) -> bool:
    """Whether a session fires it by name with its own token (`muxtower trigger` in it): one it made or that
    delivers to it, or one of its project's (delivered to a session or a role of the project, started in it, or made
    by a session of it). A session in no project fires only those. Whether it fires at all is the trigger's
    (approved, enabled)."""
    to_it = isinstance(trigger.action, DeliverAction) and trigger.action.to == session_id
    if trigger.origin.session_id == session_id or to_it:
        return True
    try:
        mine = _project(find(session_id))
    except NotFound:
        return False
    return mine is not None and mine in _projects_of(trigger, find)


def _projects_of(trigger: Trigger, find: Callable[[str], Member]) -> set[str]:
    found: set[str | None] = set()
    action = trigger.action
    sessions = [trigger.origin.session_id]
    if isinstance(action, DeliverAction):
        _, at, project = action.to.rpartition("@")
        if at:
            found.add(project)
        else:
            sessions.append(action.to)
    elif isinstance(action, StartAction):
        found.add(action.project)
    for session_id in sessions:
        if session_id:
            try:
                found.add(_project(find(session_id)))
            except NotFound:
                pass
    return {p for p in found if p}


def _aimed(me: Member, target: Member) -> None:
    """A trigger of `me`'s may reach `target`: itself, or, in a project, a session of that project. Kept for any
    target an agent may be given again; for now its triggers deliver only to itself (the owner may change it)."""
    mine = _project(me)
    if target.session.id == me.session.id:
        return
    if mine is None:
        raise Invalid("you are in no project: a trigger of yours can deliver only to you")
    if _project(target) != mine:
        raise Invalid(f"{target.session.name} is in {_project(target) or 'no project'}, not your project {mine}")


class CreateArgs(BaseModel):
    name: str = Field(pattern=NAME)
    instruction: str = Field(
        min_length=1, max_length=MAX_INSTRUCTION, description="what to do when it fires: the owner's words"
    )

    @model_validator(mode="before")
    @classmethod
    def only_to_the_caller(cls, data: Any) -> Any:
        """An agent's trigger reaches the agent itself. A node from before sends `to` (null unless its agent named
        one): a teammate named is refused, so its agent hands work over as it should."""
        if isinstance(data, dict) and "to" in data:
            if data["to"] is not None:
                raise ValueError(f"a trigger of yours delivers only to you: {TEAMMATES}")
            data = {k: v for k, v in data.items() if k != "to"}
        return data


class NoArgs(BaseModel):
    pass


class ChangeArgs(BaseModel):
    name: str
    action: Literal["pause", "resume", "delete"]


# (the trigger, the creating session's name): tells the owner's devices one waits for approval.
AskOwner = Callable[[Trigger, str], None]


class TriggerTools:
    def __init__(
        self, store: TriggerStore, tasks: TaskService, audit: AuditLog, ask_owner: AskOwner,
        forward: Forward | None = None,
    ) -> None:  # fmt: skip
        self.store = store
        self.tasks = tasks
        self.audit = audit
        self.ask_owner = ask_owner
        self.forward = forward  # on a node: the hub answers (it keeps the triggers)

    def tools(self) -> list[Tool]:
        found = [
            Tool("create_trigger", "A trigger your own watcher (cron, systemd) fires with `muxtower trigger NAME "
                 "--data -` (JSON or text, at most 64 KB, with an id); each event comes to you as a task: the "
                 "instruction, then its data. It fires only once the owner approves it. For outside events only; "
                 f"{TEAMMATES}.", CreateArgs, self.create),
            Tool("list_triggers", "Your triggers: approval, paused or on, last outcome.", NoArgs, self.listed),
            Tool("change_trigger", "Pause, resume or delete one of your triggers.", ChangeArgs, self.change),
        ]  # fmt: skip
        return [Tool(t.name, t.description, t.args, self._via_hub(t.name, t.run)) for t in found]

    def _via_hub(self, name: str, here: Callable[[Any], str]) -> Callable[[Any], str]:
        def run(args: BaseModel) -> str:
            if self.forward is None:
                return here(args)
            try:
                answered = self.forward(name, args.model_dump(), CALLER.get().session_id)
            except Unavailable as exc:
                raise Unavailable(f"the hub keeps triggers and is unreachable now ({exc}): try again later") from exc
            return here(args) if answered is None else answered

        return run

    def _me(self) -> str:
        me = CALLER.get().session_id
        if me is None:
            raise Invalid("only a session muxtower started can keep triggers: it reaches you as yourself")
        return me

    def _mine(self, name: str) -> Trigger:
        me = self._me()
        try:
            found = self.store.by_name(name)
        except NotFound:
            found = None
        if found is None or found.origin.session_id != me:
            raise NotFound(f"you have no trigger named {name!r} (list_triggers shows yours)")
        return found

    def create(self, args: CreateArgs) -> str:
        me = self.tasks.receiver(self._me(), None)
        _aimed(me, me)  # to itself, always: the owner may aim it elsewhere before approving it
        waiting = [
            t for t in self.store.all() if t.origin.session_id == me.session.id and t.approval.state == "pending"
        ]  # fmt: skip
        if len(waiting) >= MAX_PENDING:
            raise Invalid(
                f"{MAX_PENDING} triggers are waiting for the owner's approval; wait or change_trigger delete one"
            )
        spec = TriggerSpec(
            name=args.name, instruction=args.instruction.strip(), action=DeliverAction(to=me.session.id),
            dedupe=Dedupe(field=DEDUPE_FIELD), rate_per_hour=RATE_PER_HOUR,
        )  # fmt: skip
        trigger, _ = self.store.create(spec, Origin(kind="agent", session_id=me.session.id))  # its secret: never told
        caller = CALLER.get()
        self.audit.record(caller.actor, "trigger_create", trigger.id, f"{trigger.name} (agent, pending)")
        try:
            self.ask_owner(trigger, me.session.name)
        except Exception:
            logger.exception("could not ask the owner to approve trigger %s", trigger.id)
        return (
            f"Trigger {trigger.name} made for you. It waits for the owner's approval on a device (ask them): "
            f"until then its firings are logged and dropped.\nFire it: muxtower trigger {trigger.name} --data - "
            f'(the event on stdin; an "id" field skips a repeat within 7 days; at most {RATE_PER_HOUR} an hour)'
        )

    def listed(self, _: BaseModel) -> str:
        me = self._me()
        mine = [t for t in self.store.all() if t.origin.session_id == me]
        if not mine:
            return "You have no triggers."
        lines = []
        for t in mine:
            state = {"pending": "waiting for approval", "approved": "approved", "rejected": "rejected"}
            last = f"last {t.last_outcome} {t.last_fired_at:%m-%d %H:%M}" if t.last_fired_at else "never fired"
            to = t.action.to if isinstance(t.action, DeliverAction) else t.action.kind
            lines.append(
                f"{t.name} · {state[t.approval.state]} · {'on' if t.enabled else 'paused'} · to {to} · {last}"
                f" · {preview(t.instruction or '')}"
            )
        return "\n".join(lines)

    def change(self, args: ChangeArgs) -> str:
        trigger = self._mine(args.name)
        actor = CALLER.get().actor
        if args.action == "delete":
            self.store.delete(trigger.id)
            self.audit.record(actor, "trigger_delete", trigger.id, trigger.name)
            return f"Trigger {trigger.name} deleted."
        enabled = args.action == "resume"
        self.store.update(trigger.id, TriggerPatch(enabled=enabled), owner=False)
        self.audit.record(actor, "trigger_update", trigger.id, f"{trigger.name} {args.action}d")
        return f"Trigger {trigger.name} {'resumed' if enabled else 'paused'}."
