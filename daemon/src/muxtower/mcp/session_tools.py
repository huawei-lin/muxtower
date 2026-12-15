"""The MCP tools that start, rename and archive sessions: on the hub or on a device joined to it, a new one
or one resuming an agent's earlier conversation, with its role and project in a team."""

import hashlib
import json
import threading
import time
from collections.abc import Callable
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from muxtower.errors import Conflict, ConflictCode, Invalid, NotFound, Unavailable
from muxtower.infra.audit import AuditLog
from muxtower.mcp.caller import CALLER
from muxtower.mcp.tool import Tool
from muxtower.runtimes.spec import Runtime
from muxtower.sessions.archiving import Archiver
from muxtower.sessions.directory import SessionDirectory
from muxtower.sessions.endable import where_it_runs
from muxtower.sessions.launch import agent_may_ask, inherited_mode
from muxtower.sessions.launcher import Launcher
from muxtower.sessions.models import CreateSession, Session, UpdateSession
from muxtower.sessions.service import SessionService
from muxtower.teams.service import ROLE_CHARS, TeamService, fit_role

SAME_START_SECONDS = 120.0  # the same start asked again within this gets the session already started


def _untitled(schema: dict[str, Any]) -> None:
    """Its fields without their titles (their names say as much), and an optional one as its type alone (not
    `anyOf` it or null, default null: leaving it out says as much): fewer characters in every agent's context."""
    for field in schema.get("properties", {}).values():
        field.pop("title", None)
        kinds = field.get("anyOf")
        if kinds and len(kinds) == 2 and kinds[1] == {"type": "null"} and field.get("default", 0) is None:
            del field["anyOf"], field["default"]
            field.update(kinds[0])


class StartArgs(BaseModel):
    model_config = ConfigDict(json_schema_extra=_untitled)

    cwd: str | None = Field(default=None, description="folder on that machine; default: its default folder (my_team)")
    prompt: str | None = Field(default=None, description="its first message")
    name: str | None = None
    runtime: str | None = Field(default=None, description="claude-code, codex, …; default: yours")
    account_id: str | None = Field(default=None, description="CLI account ID on that machine; default: yours")
    machine: str | None = Field(default=None, description="a machine list_sessions shows (@name); default: yours")
    resume: str | None = Field(
        default=None,
        description="a Claude Code session id, Codex thread id or archived muxtower session id to resume (keeps "
        "its role and project)",
    )
    role: str | None = Field(default=None, description="free text, up to 200 chars (any more: its note)")
    project: str | None = Field(
        default=None,
        description="default: yours; another: its exact name as list_sessions shows it (any other spelling: a new "
        "project). Its folder's own project (git, or the folder's name) stays automatic unless set elsewhere",
    )
    permission_mode: str | None = Field(default=None, description="a runtime permission mode; default: yours")
    idempotency_key: str | None = Field(default=None, description="same key within 2 minutes: the same session")
    notify: Literal["all", "needs", "off"] | None = Field(
        default=None, description="its notifications (needs: only when it needs the owner); default: the owner's"
    )


class RenameArgs(BaseModel):
    session_id: str = Field(description="from list_sessions")
    name: str = Field(min_length=1, max_length=80)


class ArchiveArgs(BaseModel):
    session_id: str = Field(description="from list_sessions")


class SessionTools:
    def __init__(
        self, directory: SessionDirectory, launcher: Launcher, hub: str, machines: Callable[[], list[str]] = list,
        teams: TeamService | None = None, archiver: Archiver | None = None,
    ) -> None:  # fmt: skip
        self.directory = directory
        self.launcher = launcher
        self.hub = hub
        self.machines = machines  # the names of the nodes joined to this hub
        self.teams = teams
        self.archiver = archiver
        self.may_escalate: Callable[[], bool] = lambda: False  # `launch.agents_may_escalate`, set by the app
        self.audit: AuditLog | None = None  # set by the app: every start is recorded, however it ends
        # An archived muxtower session started again (`RecoveryService.resume`), set by the app.
        self.resume_archived: Callable[[str], Session] | None = None
        self.clock: Callable[[], float] = time.monotonic
        # Pushes of a session another session starts (`notify.agent_started`), set by the app; unset: as any.
        self.agent_started: Callable[[], str] = lambda: "all"
        self._lock = threading.Lock()
        self._starting: dict[str, threading.Lock] = {}  # one start per key at a time
        self._started: dict[str, tuple[float, str]] = {}  # key → (when, the session it started)

    def tools(self) -> list[Tool]:
        found = [
            Tool("start_session", "Start an agent session in tmux, here or on another machine: new, or resuming "
                 "a conversation. Returns once it runs (prompt sent, not waited for). The same start within 2 "
                 "minutes returns the same session; after an error, check list_sessions before retrying. "
                 "Archive sub-agents you start with archive_session once their task is done.",
                 StartArgs, self.start_session),
            Tool("rename_session", "Rename a session.", RenameArgs, self.rename_session),
        ]  # fmt: skip
        if self.archiver is not None:
            found.append(
                Tool("archive_session", "Archive a session: its agent ends, and it is kept to read (Archived).",
                     ArchiveArgs, self.archive_session)
            )  # fmt: skip
        return found

    def _node(self, machine: str | None) -> str | None:
        """The node a machine name means (None: the hub itself), however the caller capitalised it."""
        wanted = (machine or "").strip().removeprefix("@").lower()
        if not wanted or wanted == self.hub.lower():
            return None
        nodes = self.machines()
        found = next((n for n in nodes if n.lower() == wanted), None)
        if found is None:
            known = ", ".join([self.hub, *nodes])
            raise Invalid(f"no device named {machine}; start it on one of: {known}")
        return found

    def key_of(self, args: StartArgs) -> str:
        """What makes two starts the same: the key given, else the caller and every argument."""
        if args.idempotency_key:
            return f"key:{args.idempotency_key}"
        asked = args.model_dump(exclude={"idempotency_key"})
        body = json.dumps([CALLER.get().session_id or CALLER.get().actor, asked], sort_keys=True, ensure_ascii=False)
        return "args:" + hashlib.sha256(body.encode()).hexdigest()

    def start_session(self, args: StartArgs) -> str:
        """Starts it, or (the same start asked again: a caller retrying one it took for failed) returns the
        session that start made. Once a session exists the call never fails: what could not be done after
        (its name, role, project) is said in the answer instead."""
        key = self.key_of(args)
        with self._lock:
            now = self.clock()
            self._started = {k: v for k, v in self._started.items() if now - v[0] < SAME_START_SECONDS}
            gate = self._starting.setdefault(key, threading.Lock())
        started = self.clock()
        outcome, session_id = "error", None
        try:
            with gate:  # the same start asked twice at once: the second waits, then finds the first's session
                if (earlier := self._started.get(key)) is not None and (again := self._already(earlier[1])):
                    outcome, session_id = "already started", earlier[1]
                    return again
                text, session_id = self._start(self._in_callers_project(args), CALLER.get().session_id)
                self._started[key] = (self.clock(), session_id)
                outcome = "started"
                return text
        finally:
            if self.audit is not None:
                where = args.machine or self.hub
                took = self.clock() - started
                detail = f"machine={where} cwd={args.cwd or '-'} outcome={outcome} took={took:.1f}s"
                self.audit.record(CALLER.get().actor, "mcp:start_session", session_id, detail)

    def _in_callers_project(self, args: StartArgs) -> StartArgs:
        """No project given: the calling session's, kept as set. Not for one resumed (it keeps its own), nor
        for a caller that is no session (a device), nor when the caller has none (only its folder's name)."""
        caller = CALLER.get().session_id
        if args.project or args.resume or caller is None or self.teams is None:
            return args
        try:
            mine = self.teams.find(caller)
        except Exception:  # noqa: BLE001 - no default then: its git or folder, as for a device
            return args
        if mine.project_source == "folder":
            return args
        return args.model_copy(update={"project": mine.project})

    def start_as(self, args: StartArgs, actor: str) -> str:
        """Starts a session for someone not calling a tool (a trigger), the same way, never resuming one and
        never asking for another permission mode than given; its id. Audited as that actor."""
        args = args.model_copy(update={"resume": None})
        outcome, session_id = "error", None
        try:
            _, session_id = self._start(args)
            outcome = "started"
            return session_id
        finally:
            if self.audit is not None:
                detail = f"machine={args.machine or self.hub} cwd={args.cwd or '-'} outcome={outcome}"
                self.audit.record(actor, "start_session", session_id, detail)

    def _archived(self, session_id: str) -> bool:
        try:
            return self.directory.get(session_id).archived_at is not None
        except NotFound:
            return False

    def _already(self, session_id: str) -> str | None:
        try:
            s = self.directory.get(session_id)
        except NotFound:
            return None  # gone since: a start asked again is a new one
        where = s.node or self.hub
        return (
            f"Already started {s.name} ({s.id}) on {where} in {s.folder}: the same start was asked within the last "
            "2 minutes, so no second session was started."
        )

    def _start(self, args: StartArgs, starter: str | None = None) -> tuple[str, str]:
        """`starter`: the session asking (None: the owner, a device, a trigger)."""
        if args.resume and self.resume_archived and self._archived(args.resume):
            archived = self.directory.get(args.resume)
            if args.account_id is not None and args.account_id != archived.account_id:
                raise Conflict(
                    "the selected account differs from the archived session's account",
                    code=ConflictCode.ACCOUNT_MISMATCH,
                )
            started = self.resume_archived(args.resume)  # its own machine, folder and options
            where = started.node or self.hub
            folder = self._started_folder(started)
            return f"Started {started.name} ({started.id}) again on {where} in {folder}, as it was.", started.id
        node = self._node(args.machine)
        parent = self._starter_session(starter)
        runtime_name = args.runtime or (parent.runtime if parent else None) or "claude-code"
        local: SessionService | None = getattr(self.directory, "local", None)
        target_runtime = local.resolve_runtime(runtime_name) if local is not None else None
        inherited = self._inherited_mode(parent, target_runtime, runtime_name)
        permission_mode = args.permission_mode if args.permission_mode is not None else inherited
        if permission_mode and target_runtime is not None and local is not None:
            # Never above what the owner set up or already granted the calling session (`sessions/launch.py`).
            agent_may_ask(
                target_runtime.config,
                permission_mode,
                local.launch_defaults(target_runtime.name)[0],
                self.may_escalate(),
                inherited,
            )
        resolved_runtime = target_runtime.name if target_runtime is not None else runtime_name
        account_id = args.account_id
        if (
            account_id is None
            and not args.resume
            and parent is not None
            and parent.account_id is not None
            and node == parent.node
            and resolved_runtime == parent.runtime
        ):
            account_id = parent.account_id
        request = CreateSession(
            runtime=runtime_name, cwd=args.cwd, name=args.name, resume=args.resume, prompt=args.prompt, node=node,
            permission_mode=permission_mode, account_id=account_id,
        )  # fmt: skip
        try:
            created = self.launcher.create(request)
        except (Conflict, Unavailable) as exc:
            if node is None:
                raise
            detail = f"could not start it on {node}: {exc}"
            if isinstance(exc, Conflict):
                raise Conflict(detail, code=exc.response.code, login=exc.response.login) from exc
            raise type(exc)(detail) from exc
        # It runs: from here nothing fails the call (a caller told it failed starts it again: a duplicate).
        notes: list[str] = []
        if parent is not None and parent.auto_approve and created.can_auto_approve:
            try:
                created = self.directory.update(created.id, UpdateSession(auto_approve=True))
            except Exception as exc:  # noqa: BLE001 - said in the answer, the session stays
                notes.append(f"auto-approve was not set ({exc})")
        try:
            self._quiet(created.id, starter, args.notify)
        except Exception as exc:  # noqa: BLE001 - said in the answer, the session stays
            notes.append(f"its notifications were not set ({exc})")
        if args.name:  # a name an agent chose for a teammate: kept like a rename (`sessions/naming.py`)
            try:
                created = self.directory.update(created.id, UpdateSession(name=args.name))
            except Exception as exc:  # noqa: BLE001 - said in the answer, the session stays
                notes.append(f"its name was not set ({exc}): rename_session")
        team = ""
        if self.teams is not None:
            team, team_notes = self._join_team(created, args)
            notes += team_notes
        default = "" if args.cwd else " (the machine's default folder)"
        cleanup = " Archive it with archive_session once its task is done." if starter is not None else ""
        note = "".join(f" NOTE: {n}." for n in notes)
        folder = self._started_folder(created)
        text = f"Started {created.name} ({created.id}) on {node or self.hub} in {folder}{default}.{team}{cleanup}{note}"
        return text, created.id

    def _started_folder(self, session: Session) -> str:
        # A fresh launch can return the local service's raw view. A failed read must not fail the start.
        try:
            return self.directory.get(session.id).folder
        except Exception:  # noqa: BLE001 - the session is already running
            return session.folder

    def _starter_session(self, starter: str | None) -> Session | None:
        if starter is None:
            return None
        try:
            return self.directory.get(starter)
        except (NotFound, KeyError, AttributeError):
            return None

    def _inherited_mode(self, parent: Session | None, target: Runtime | None, runtime_name: str) -> str | None:
        if parent is None or not parent.permission_mode:
            return None
        if target is None:
            return parent.permission_mode if parent.runtime == runtime_name else None
        local: SessionService | None = getattr(self.directory, "local", None)
        parent_rt = local.runtimes.get(parent.runtime) if local is not None else None
        return inherited_mode(parent.permission_mode, parent_rt.config if parent_rt else None, target.config)

    def _quiet(self, session_id: str, starter: str | None, asked: str | None) -> None:
        """Started by another session: kept as its starter, with the pushes the owner gives such sessions
        (`notify.agent_started`) or those the starter asked for. Asked by no session: only what was asked."""
        marks = getattr(self.directory, "marks", None)  # none: a directory that keeps no marks
        if marks is None:
            return
        if starter is not None:
            marks.started_by_agent(session_id, starter, asked or self.agent_started())
        elif asked is not None:
            marks.set_notify(session_id, asked)
            marks.set_auto_read(session_id, asked != "all")

    def _join_team(self, created: Session, args: StartArgs) -> tuple[str, list[str]]:
        """Its role and project, each on its own: one that cannot be set costs the other nothing. A role too
        long for one is cut: its first part the role, the rest its note (`fit_role`)."""
        teams = self.teams
        assert teams is not None
        notes: list[str] = []
        if args.resume:
            try:
                teams.resumed(created.id, args.resume)
            except Exception as exc:  # noqa: BLE001 - said in the answer, the session stays
                notes.append(f"its earlier role and project were not taken over ({exc}): set_role, set_project")
        if args.role:
            role, note = fit_role(args.role)
            try:
                teams.set_role(created.id, role, note)
                if note:
                    notes.append(
                        f"its role was longer than {ROLE_CHARS} characters: its role is {role!r}, the rest its note"
                    )
            except Exception as exc:  # noqa: BLE001 - said in the answer, the session stays
                notes.append(f"its role was not set ({exc}): set_role")
        if args.project:
            try:
                teams.join(created.id, args.project)
            except Exception as exc:  # noqa: BLE001 - said in the answer, the session stays
                notes.append(f"its project was not set ({exc}): set_project")
        try:
            m = teams.member(created)
        except Exception as exc:  # noqa: BLE001 - said in the answer, the session stays
            notes.append(f"its team could not be read ({exc}): my_team")
            return "", notes
        return f" Role: {m.role or 'none yet'}; project {m.project}.", notes

    def rename_session(self, args: RenameArgs) -> str:
        session = self.directory.update(args.session_id, UpdateSession(name=args.name))
        return f"Renamed {session.id} to {session.name}."

    def archive_session(self, args: ArchiveArgs) -> str:
        assert self.archiver is not None
        session = self.directory.get(args.session_id)
        if not self.archiver.archive(args.session_id):
            return (
                f"Hidden {session.id} in muxtower, not archived: it runs in {where_it_runs(session)}, which muxtower "
                f"cannot end, so it goes on there. To end it, do so in {where_it_runs(session)}."
            )
        return f"Archived {args.session_id}: its agent has ended; it is kept to read under Archived."
