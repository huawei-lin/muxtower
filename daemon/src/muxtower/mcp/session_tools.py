"""The MCP tools that start, rename and archive sessions: on the hub or on a device joined to it, a new one
or one resuming an agent's earlier conversation, with its role and project in a team."""

import hashlib
import json
import os
import threading
import time
from collections.abc import Callable
from contextlib import AbstractContextManager, nullcontext
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from muxtower.errors import Conflict, ConflictCode, Invalid, NotFound, Unavailable
from muxtower.infra.audit import AuditLog
from muxtower.mcp.caller import CALLER
from muxtower.mcp.sender import caller_label, head
from muxtower.mcp.tool import Tool
from muxtower.nodes.labels import MachineLabels
from muxtower.runtimes.models import DEFAULT_RUNTIME
from muxtower.runtimes.spec import Runtime
from muxtower.sessions.archiving import Archiver
from muxtower.sessions.directory import SessionDirectory
from muxtower.sessions.endable import where_it_runs
from muxtower.sessions.fork import ForkService
from muxtower.sessions.launch import agent_may_ask, inherited_mode
from muxtower.sessions.launcher import Launcher
from muxtower.sessions.models import CreateSession, ForkSession, Session, UpdateSession
from muxtower.sessions.name_rules import SessionName
from muxtower.sessions.service import SessionService
from muxtower.sessions.shell_prefix import refuse, refuse_slash, runtime_prefixes, runtime_slash_commands
from muxtower.teams.service import NOTE_CHARS, ROLE_CHARS, TeamService, fit_role, joined_role
from muxtower.teams.tasks import TaskService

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


def _folder(path: str) -> str:
    return os.path.normpath(os.path.expanduser(path)) if path else ""


class StartArgs(BaseModel):
    model_config = ConfigDict(json_schema_extra=_untitled)

    cwd: str | None = Field(default=None, description="folder on that machine; default: its default folder (my_team)")
    prompt: str | None = Field(default=None, description="its first message")
    name: SessionName | None = None
    runtime: str | None = Field(default=None, description="claude-code, codex, …; default: yours")
    account_id: str | None = Field(default=None, description="CLI account ID on that machine; default: yours")
    machine: str | None = Field(default=None, description="a machine list_sessions shows (@name); default: yours")
    resume: str | None = Field(
        default=None,
        description="a Claude Code session id, Codex thread id or archived muxtower session id to resume (keeps "
        "its role and project)",
    )
    role: str | None = Field(
        default=None,
        description="a few words, ~40 chars shown (over 200: the rest goes to its note)",
    )
    note: str | None = Field(default=None, description="what it does, its scope and rules")
    project: str | None = Field(
        default=None,
        description="default: yours; another: its exact name as list_sessions shows it (any other spelling: a new "
        "project). Its folder's own project (git, or the folder's name) stays automatic unless set elsewhere",
    )
    permission_mode: str | None = Field(default=None, description="a runtime permission mode; default: yours")
    model: str | None = None
    effort: str | None = None
    idempotency_key: str | None = Field(default=None, description="same key within 2 minutes: the same session")
    notify: Literal["all", "needs", "off"] | None = Field(
        default=None, description="its notifications (needs: only when it needs the owner); default: the owner's"
    )


class RenameArgs(BaseModel):
    session_id: str = Field(description="from list_sessions")
    name: SessionName = Field(min_length=1, max_length=80)


class ArchiveArgs(BaseModel):
    session_id: str = Field(description="from list_sessions")


class ForkArgs(BaseModel):
    model_config = ConfigDict(json_schema_extra=_untitled)

    session_id: str | None = Field(default=None, description="from list_sessions; default: yours")
    name: SessionName | None = None
    prompt: str | None = Field(default=None, description="optional first message")
    cwd: str | None = Field(default=None, description="folder override; default: parent's")
    permission_mode: str | None = Field(default=None, description="runtime mode override; default: parent's")
    role: str | None = Field(default=None, description="short role label")
    note: str | None = Field(default=None, description="scope and rules")
    project: str | None = Field(default=None, description="default: parent's")
    idempotency_key: str | None = Field(default=None, description="same key within 2 minutes: same session")
    notify: Literal["all", "needs", "off"] | None = None


class SessionTools:
    def __init__(
        self, directory: SessionDirectory, launcher: Launcher, hub: str, machines: Callable[[], list[str]] = list,
        teams: TeamService | None = None, archiver: Archiver | None = None, forker: ForkService | None = None,
    ) -> None:  # fmt: skip
        self.directory = directory
        self.launcher = launcher
        self.hub = hub
        self.machines = machines  # the names of the nodes joined to this hub
        self.labels: MachineLabels | None = None  # the owner's labels: a machine is given by its name or its label
        self.teams = teams
        self.archiver = archiver
        self.forker = forker
        self.may_escalate: Callable[[], bool] = lambda: False  # `launch.agents_may_escalate`, set by the app
        self.audit: AuditLog | None = None  # set by the app: every start is recorded, however it ends
        # An archived muxtower session started again (`RecoveryService.resume`: its id, another folder when its
        # own is gone), set by the app.
        self.resume_archived: Callable[[str, str | None], Session] | None = None
        # The team's tasks (`send_task`): the prompt of an archived session resumed goes as one. Set by the app.
        self.tasks: TaskService | None = None
        # Holds the alerts of sessions new since it began until a start has set their pushes (`PushService.
        # starting`); set by the app.
        self.starting: Callable[[], AbstractContextManager[None]] = nullcontext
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
        if self.forker is not None:
            found.append(
                Tool(
                    "fork_session",
                    "Fork a session's conversation into a new independent session (default: yours), leaving the "
                    "original untouched. Archive it with archive_session once done.",
                    ForkArgs,
                    self.fork_session,
                )
            )
        return found

    def _node(self, machine: str | None) -> str | None:
        """The node a machine's name or label means (None: the hub itself), however the caller capitalised it. A
        label is unique and never another machine's name (`nodes/labels.py`): either means one machine."""
        wanted = (machine or "").strip().removeprefix("@")
        if not wanted:
            return None
        nodes = self.machines()
        every = [self.hub, *nodes]
        if self.labels is not None:
            found = self.labels.resolve(wanted, every)
        else:
            found = next((n for n in every if n.lower() == wanted.lower()), None)
        if found is None:
            raise Invalid(f"no device named {machine}; start it on one of: {', '.join(map(self._shown, every))}")
        return None if found == self.hub else found

    def _shown(self, machine: str) -> str:
        label = self.labels.label(machine) if self.labels is not None else None
        return f"{label} ({machine})" if label else machine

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
        written = args.prompt  # as given: an archived session resumed gets it as a task, which heads it itself
        if args.prompt:  # an agent's first words to it: headed with who sent them, as send_message heads its own
            label = caller_label(CALLER.get(), self.directory, self.teams)
            args = args.model_copy(update={"prompt": head(args.prompt, label)})
            if not CALLER.get().is_owner:
                self._refuse_shell(args)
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
                text, session_id = self._start(self._in_callers_project(args), CALLER.get().session_id, written)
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
        self._refuse_shell(args)  # a trigger's prompt carries its event's data
        outcome, session_id = "error", None
        try:
            _, session_id = self._start(args)
            outcome = "started"
            return session_id
        finally:
            if self.audit is not None:
                detail = f"machine={args.machine or self.hub} cwd={args.cwd or '-'} outcome={outcome}"
                self.audit.record(actor, "start_session", session_id, detail)

    def _refuse_shell(self, args: StartArgs) -> None:
        """A first prompt from anyone but the owner, none of whose lines would run as a shell command or a slash
        command agents may not send (`sessions/shell_prefix.py`); by the runtime as this machine has it."""
        if not args.prompt:
            return
        parent = self._starter_session(CALLER.get().session_id)
        runtime_name = args.runtime or (parent.runtime if parent else None) or DEFAULT_RUNTIME
        self._refuse_shell_text(runtime_name, args.prompt)

    def _refuse_shell_text(self, runtime_name: str, prompt: str) -> None:
        try:
            runtime = self.directory.local.resolve_runtime(runtime_name)
        except Invalid:
            return  # not one known here (a node's own): its start says so, or its node runs it
        where = f"a new {runtime.config.display_label} session"
        refuse(prompt, runtime_prefixes(runtime), where)
        refuse_slash(prompt, runtime_slash_commands(runtime), where)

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

    def _start(self, args: StartArgs, starter: str | None = None, written: str | None = None) -> tuple[str, str]:
        """`starter`: the session asking (None: the owner, a device, a trigger). `written`: its prompt as given,
        before its head (an archived session resumed gets it as a task)."""
        if args.resume and self.resume_archived and self._archived(args.resume):
            return self._resume(args, starter, written)
        node = self._node(args.machine)
        parent = self._starter_session(starter)
        runtime_name = args.runtime or (parent.runtime if parent else None) or DEFAULT_RUNTIME
        local: SessionService | None = getattr(self.directory, "local", None)
        target_runtime: Runtime | None = None
        if local is not None:
            try:
                target_runtime = local.resolve_runtime(runtime_name)
            except Invalid:
                target_runtime = None  # not one known here (a node's own): its start says so, or its node runs it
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
            permission_mode=permission_mode, account_id=account_id, model=args.model, effort=args.effort,
        )  # fmt: skip
        notes: list[str] = []
        # Its pushes are set once it runs, and it may show a prompt before that: its alert waits for them.
        with self.starting():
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
        if args.prompt and node is None and not self._says_prompt(resolved_runtime):
            notes.append("its prompt was passed as `-- <prompt>`; this runtime does not say how it takes a prompt")
        default = "" if args.cwd else " (the machine's default folder)"
        cleanup = " Archive it with archive_session once its task is done." if starter is not None else ""
        note = "".join(f" NOTE: {n}." for n in notes)
        folder = self._started_folder(created)
        text = f"Started {created.name} ({created.id}) on {node or self.hub} in {folder}{default}.{team}{cleanup}{note}"
        return text, created.id

    def _resume(self, args: StartArgs, starter: str | None, written: str | None) -> tuple[str, str]:
        """An archived muxtower session started again as it was: on its machine, in its folder, with its agent,
        account and options (`RecoveryService.resume`). What would start it otherwise is refused before anything
        starts; its name, role, note, project and notifications are set as for a new one, and its prompt goes as
        a task from the caller, typed once it is first idle at its prompt (`TaskService.after_start`)."""
        archived = self.directory.get(args.resume or "")
        if args.account_id is not None and args.account_id != archived.account_id:
            raise Conflict(
                "the selected account differs from the archived session's account",
                code=ConflictCode.ACCOUNT_MISMATCH,
            )
        if args.runtime is not None and not self._same_runtime(args.runtime, archived.runtime):
            raise Invalid(f"an archived session resumes as it was: runtime can't be changed here ({archived.runtime})")
        if args.machine is not None and self._node(args.machine) != archived.node:
            where = archived.node or self.hub
            raise Invalid(f"an archived session resumes as it was: machine can't be changed here (it ran on {where})")
        if args.permission_mode is not None and args.permission_mode != archived.permission_mode:
            raise Invalid("an archived session resumes as it was: permission_mode can't be changed here")
        if args.model is not None:
            raise Invalid("an archived session resumes as it was: model can't be changed here")
        if args.effort is not None:
            raise Invalid("an archived session resumes as it was: effort can't be changed here")
        cwd = None
        if args.cwd is not None and _folder(args.cwd) != _folder(archived.cwd or ""):
            blocked = archived.resume_blocked
            if blocked is None or blocked.code != "folder":
                raise Invalid(
                    "an archived session resumes as it was: cwd can't be changed here (only when its folder is "
                    f"gone; it is {archived.cwd})"
                )
            cwd = args.cwd  # its own folder is gone: another one, as the app offers
        if written and self.tasks is None:
            raise Unavailable("an archived session resumes here without a prompt: send_task it once it runs")
        assert self.resume_archived is not None
        started = self.resume_archived(archived.id, cwd)  # its own machine, folder and options
        # It runs: from here nothing fails the call (a caller told it failed starts it again: a duplicate).
        notes: list[str] = []
        if written:
            assert self.tasks is not None
            try:
                self.tasks.after_start(archived.id)  # under its own id, wherever it runs
                self.tasks.send(starter, CALLER.get().actor, archived.id, written, wait=False)
                notes.append("its prompt was sent as a task from you: it gets it once it is idle at its prompt")
            except Exception as exc:  # noqa: BLE001 - said in the answer, the session stays
                notes.append(f"its prompt was not sent ({exc}): send_task it")
        if args.notify is not None:
            try:
                self._quiet(started.id, None, args.notify)  # only what was asked: it keeps its starter, if any
            except Exception as exc:  # noqa: BLE001 - said in the answer, the session stays
                notes.append(f"its notifications were not set ({exc})")
        if args.name:
            try:
                started = self.directory.update(started.id, UpdateSession(name=args.name))
            except Exception as exc:  # noqa: BLE001 - said in the answer, the session stays
                notes.append(f"its name was not set ({exc}): rename_session")
        team = ""
        if self.teams is not None and (args.role or args.note or args.project):
            team, team_notes = self._join_team(started, args, own_team=True)
            notes += team_notes
        where = started.node or self.hub
        folder = self._started_folder(started)
        note = "".join(f" NOTE: {n}." for n in notes)
        return f"Started {started.name} ({started.id}) again on {where} in {folder}, as it was.{team}{note}", started.id

    def _says_prompt(self, runtime: str) -> bool:
        """Whether this machine's runtime says how its CLI takes a first prompt (`prompt_args`)."""
        try:
            return bool(self.directory.local.resolve_runtime(runtime).config.prompt_args)
        except Exception:  # noqa: BLE001 - not known here (the start would have failed): nothing to say
            return True

    def _same_runtime(self, asked: str, its: str) -> bool:
        """Whether a runtime asked for names the archived session's (by name or binary, as a start reads it)."""
        if asked == its:
            return True
        try:
            return self.directory.local.resolve_runtime(asked).name == self.directory.local.resolve_runtime(its).name
        except Exception:  # noqa: BLE001 - one this machine does not know: only the same name is the same
            return False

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

    def _join_team(self, created: Session, args: StartArgs, own_team: bool = False) -> tuple[str, list[str]]:
        """Its role and project, each on its own: one that cannot be set costs the other nothing. A role too
        long for one is cut: its first part the role, the rest its note (`fit_role`). `own_team`: an archived session
        started again, whose team is its own still (nothing to take over)."""
        teams = self.teams
        assert teams is not None
        notes: list[str] = []
        if args.resume and not own_team:
            try:
                teams.resumed(created.id, args.resume)
            except Exception as exc:  # noqa: BLE001 - said in the answer, the session stays
                notes.append(f"its earlier role and project were not taken over ({exc}): set_role, set_project")
        if args.role or args.note:
            try:
                # A note alone keeps the role it has (a resumed session's).
                kept = args.role or teams.member(created).role or ""
                role, note = fit_role(kept, args.note)
                teams.set_role(created.id, role, note)
                if len(" ".join(kept.split())) > ROLE_CHARS:
                    after = " after the note given" if args.note else ""
                    notes.append(
                        f"its role was longer than {ROLE_CHARS} characters: its role is {role!r}, the rest its "
                        f"note{after}"
                    )
                if len(joined_role(kept, args.note)[1]) > NOTE_CHARS:
                    notes.append(f"its note was cut to {NOTE_CHARS} characters")
                if note and not role:
                    notes.append("a note shows only with a role: give it one (set_role)")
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
        ended = self.archiver.archive(args.session_id)
        if session.id != args.session_id and session.archived_at:  # the Remote Control session of an archived one
            of = f"the Remote Control session of {session.id}, which is archived already (kept to read under Archived)"
            if not ended:
                return (
                    f"Hidden {args.session_id} in muxtower, not archived: it was {of}, and Remote Control says it "
                    "still runs somewhere muxtower cannot end."
                )
            return f"Archived {args.session_id}: it was {of}."
        if not ended:
            return (
                f"Hidden {session.id} in muxtower, not archived: it runs in {where_it_runs(session)}, which muxtower "
                f"cannot end, so it goes on there. To end it, do so in {where_it_runs(session)}."
            )
        return f"Archived {args.session_id}: its agent has ended; it is kept to read under Archived."

    def _fork_key(self, target_id: str, args: ForkArgs) -> str:
        if args.idempotency_key:
            return f"fork:key:{args.idempotency_key}"
        asked = args.model_dump(exclude={"idempotency_key"})
        asked["session_id"] = target_id
        body = json.dumps([CALLER.get().session_id or CALLER.get().actor, asked], sort_keys=True, ensure_ascii=False)
        return "fork:args:" + hashlib.sha256(body.encode()).hexdigest()

    def fork_session(self, args: ForkArgs) -> str:
        """Forks an existing session's conversation into a new independent session (default: the caller's own)."""
        assert self.forker is not None
        caller = CALLER.get()
        target_id = args.session_id or caller.session_id
        if not target_id:
            raise Invalid("session_id is required when not called from a session")
        parent = self.directory.get(target_id)
        if args.permission_mode:
            local = self.directory.local
            try:
                runtime = local.resolve_runtime(parent.runtime)
            except Invalid:
                runtime = None
            if runtime is not None:
                agent_may_ask(
                    runtime.config, args.permission_mode, local.launch_defaults(runtime.name)[0], self.may_escalate()
                )
        headed_prompt = args.prompt
        if headed_prompt:
            label = caller_label(caller, self.directory, self.teams)
            headed_prompt = head(headed_prompt, label)
            if not caller.is_owner:
                self._refuse_shell_text(parent.runtime, headed_prompt)
        key = self._fork_key(target_id, args)
        with self._lock:
            now = self.clock()
            self._started = {k: v for k, v in self._started.items() if now - v[0] < SAME_START_SECONDS}
            gate = self._starting.setdefault(key, threading.Lock())
        started = self.clock()
        outcome, created_id = "error", None
        try:
            with gate:
                if (earlier := self._started.get(key)) is not None and (again := self._already(earlier[1])):
                    outcome, created_id = "already forked", earlier[1]
                    return again
                req = ForkSession(
                    name=args.name,
                    prompt=headed_prompt,
                    cwd=args.cwd,
                    permission_mode=args.permission_mode,
                )
                notes: list[str] = []
                with self.starting():
                    created = self.forker.fork(target_id, req)
                    created_id = created.id
                    try:
                        self._quiet(created.id, caller.session_id, args.notify)
                    except Exception as exc:  # noqa: BLE001 - said in the answer, the session stays
                        notes.append(f"its notifications were not set ({exc})")
                team = ""
                if self.teams is not None and (args.role or args.note or args.project):
                    team_args = StartArgs(role=args.role, note=args.note, project=args.project)
                    team, team_notes = self._join_team(created, team_args, own_team=True)
                    notes += team_notes
                self._started[key] = (self.clock(), created.id)
                outcome = "forked"
                where = created.node or self.hub
                folder = self._started_folder(created)
                cleanup = " Archive it with archive_session once its task is done." if caller.session_id else ""
                note = "".join(f" NOTE: {n}." for n in notes)
                return (
                    f"Forked {parent.name} ({parent.id}) into {created.name} ({created.id}) on {where} in {folder}."
                    f"{team}{cleanup}{note}"
                )
        finally:
            if self.audit is not None:
                took = self.clock() - started
                detail = f"from={target_id} outcome={outcome} took={took:.1f}s"
                self.audit.record(caller.actor, "mcp:fork_session", created_id, detail)
