"""Session lifecycle and views: create, list, rename, terminate, hook ingestion."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import secrets
import threading
import time
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from muxtower.agents.account_launch import AccountLaunch
from muxtower.agents.account_models import AccountBinding, AccountInfo
from muxtower.agents.account_readers import AccountReaders
from muxtower.agents.accounts import Accounts
from muxtower.agents.home import AgentHome
from muxtower.concierge.store import CONCIERGE_FILES
from muxtower.continuing.login import check_login
from muxtower.errors import Conflict, ConflictCode, Invalid, NotFound, Unauthorized, Unavailable
from muxtower.hooks.events import HookEvent, HookResult, apply_event
from muxtower.hooks.file_events import FILE_HOOKS, LocalReport
from muxtower.hooks.guard_file import guard_file, guard_text, read_guard
from muxtower.hooks.harnesses import harness
from muxtower.hooks.linked import LinkedEvent, apply_linked
from muxtower.hooks.ports import HOOK_TOKEN_ENV, MCP_SERVER, MCP_TOKEN_ENV, HookLaunch, LaunchEnvironment, session_token
from muxtower.hooks.relay import sweep_private, write_private
from muxtower.infra.requirements import tmux_missing
from muxtower.runtimes.concierge_config import MUXTOWER_TOOLS
from muxtower.runtimes.mcp_env import mcp_env
from muxtower.runtimes.model_discovery import ModelCatalog
from muxtower.runtimes.models import ATTENTION_STATES, AgentState
from muxtower.runtimes.spec import Runtime, RuntimeConfig
from muxtower.security.models import FailureKind, NotAGuess
from muxtower.sessions import pane_threads
from muxtower.sessions.interrupted import stored_options
from muxtower.sessions.launch import launch_args, normalize_effort, normalize_model, prepare_cwd
from muxtower.sessions.launch_files import LAUNCH_FILE_MAX_AGE, LaunchFiles
from muxtower.sessions.launch_prefs import LaunchPrefsStore
from muxtower.sessions.link_files import LinkFiles
from muxtower.sessions.linking import Linker
from muxtower.sessions.live import Effective, HookState, LiveSession, merge
from muxtower.sessions.models import CreateSession, Session, StateSource, UpdateSession
from muxtower.sessions.names import MUXTOWER, SessionNames
from muxtower.sessions.naming import as_seen, chosen
from muxtower.sessions.ports import SessionRecord, SessionRepository, SessionSource
from muxtower.sessions.stopping import Closing, StopEscalation
from muxtower.sessions.transcript_formats import TRANSCRIPT_FORMATS, agent_id_of
from muxtower.sessions.views import session_view
from muxtower.terminal.ports import PaneInfo, TmuxPort

if TYPE_CHECKING:
    from muxtower.sessions.fresh_start import FreshStarts
    from muxtower.sessions.segments import SessionSegmentStore

logger = logging.getLogger("muxtower.sessions")
AccountInfos = list[AccountInfo]

DEFAULT_COLS, DEFAULT_ROWS = 120, 40
READ_ATTEMPTS = 2  # reads of a pane's open rollouts for one report while conflict evidence keeps moving


@dataclass(frozen=True)
class SessionConfig:
    socket: str
    adopt_sockets: list[str]
    local_url: str
    state_dir: Path


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _max_time(*times: datetime | None) -> datetime | None:
    found = [t for t in times if t is not None]
    return max(found) if found else None


def _hook_wall(raw: str | None) -> datetime | None:
    if not raw:
        return None
    try:
        wall = json.loads(raw).get("wall")
    except (ValueError, TypeError, AttributeError):
        return None
    return datetime.fromtimestamp(float(wall), UTC) if wall is not None else None


def is_activity_hook(event: HookEvent) -> bool:
    """Whether `event` is real conversation/tool activity rather than process boot, shutdown, or an idle reminder."""
    if event.hook_event_name in ("SessionStart", "SessionEnd"):
        return False
    return not (event.hook_event_name == "Notification" and event.notification_type == "idle_prompt")


def brings_mcp(args: Sequence[str]) -> bool:
    return any(a == "--mcp-config" or a.startswith("--mcp-config=") or f"mcp_servers.{MCP_SERVER}" in a for a in args)


def named(config: RuntimeConfig, name: str | None, args: Sequence[str]) -> list[str]:
    """The arguments that give the agent its name in muxtower (`RuntimeConfig.name_args`), unless `args`
    give it one (`name_options`, also as `--name=…`)."""
    if not name or not config.name_args or (args and not args[0].startswith("-")):
        return []  # nothing to give, or a subcommand (`claude auth login`), which takes no session name
    given = any(a in config.name_options or any(a.startswith(f"{o}=") for o in config.name_options) for a in args)
    return [] if given else [a.replace("{name}", name) for a in config.name_args]


def guarded_tools(
    runtime: Runtime, concierge: bool, ours: Callable[[], list[str]] | None = None
) -> tuple[str, ...] | None:
    """The only tools a session may use, for its hooks' guard: the concierge's, from its runtime's [concierge]
    (muxtower's alone if that table is gone), muxtower's by their exact names when `ours` lists them (its MCP
    tools: a tool added later reaches a running concierge's guard file in place, `update_guard`); None for any
    other session. Conflict when its harness has no guard: the concierge never runs unguarded."""
    if not concierge:
        return None
    table = runtime.config.concierge
    harnessed = harness(runtime.config.hooks)
    if harnessed is None or not harnessed.guards:
        raise Conflict(f"{runtime.name} cannot keep the concierge to muxtower's tools")
    allowed = list(table.allowed_tools) if table is not None else [MUXTOWER_TOOLS]
    if ours is not None and MUXTOWER_TOOLS in allowed:
        exact = [f"mcp__{MCP_SERVER}__{name}" for name in ours()]
        allowed = [*exact, *(a for a in allowed if a != MUXTOWER_TOOLS)]
    return tuple(allowed)


Names = list[str]  # said outside the class, whose `list` method would shadow the builtin


class SessionService:
    def __init__(
        self,
        repo: SessionRepository,
        tmux: TmuxPort,
        runtimes: dict[str, Runtime],
        config: SessionConfig,
        accounts: AccountLaunch | None = None,
    ) -> None:
        self.repo = repo
        self.tmux = tmux
        self.runtimes = runtimes
        self.config = config
        self.accounts = accounts
        self.default_accounts = Accounts(runtimes={name: runtime.config for name, runtime in runtimes.items()})
        self.account_readers: AccountReaders | None = None
        self.archived_accounts: Callable[[str, str], list[AccountBinding | None]] = lambda _runtime, _agent: []
        self.live: dict[str, LiveSession] = {}
        # Since when each session's launch options are in force: its last start here, or a change while it slept.
        self.options_at: dict[str, datetime] = {}
        self.gone: Callable[[str], None] = lambda _: None  # it ended or was interrupted (writes/)
        # Its pane closed on its own and it was let go: as it was last seen (`notify/ended.py`).
        self.vanished: Callable[[Session], None] = lambda _: None
        # Its record went (closed, lost, or not recovered): what else is kept of it goes unless archived (`tokens/`).
        self.forgotten: Callable[[str], None] = lambda _: None
        self.fresh_starts: FreshStarts | None = None  # set by the app (`sessions/fresh_start.py`)
        self.segments: SessionSegmentStore | None = None  # set by the app (`sessions/segments.py`)
        # Its pane gone: whether it was started again moments ago and is put back instead (`recovery/`).
        self.ended_early: Callable[[SessionRecord], bool] = lambda _: False
        # its agent said a typed prompt went in (a runtime's `submit.hook_events`): `terminal/submit.py`
        # (the prompt as the hook gives it; None when it does not).
        self.prompt_submitted: Callable[[str, str | None], None] = lambda _id, _prompt: None
        self.auto_approve_enabled: Callable[[str], None] = lambda _: None  # auto-approve turned on (`approval/auto.py`)
        # A runtime's default permission mode and arguments (`[launch]`), set by the app.
        self.launch_defaults: Callable[[str], tuple[str, list[str]]] = lambda _: ("agent", [])
        self.launch_prefs: LaunchPrefsStore | None = None
        self.model_catalog: ModelCatalog | None = None
        # Where a session given no folder starts (`[sessions] default_cwd`, read each time): home, unset.
        self.default_folder: Callable[[], str] = lambda: os.path.expanduser("~")
        self.linker: Linker | None = None  # set by the app: links panes to their agent's server (`linking.py`)
        # Set by the app: an interrupted session's agent id, found in its agent's store when never linked.
        self.find_agent: Callable[[SessionRecord], str | None] | None = None
        # Whether a session is the concierge (set by the app): its hooks then keep it to its runtime's
        # [concierge] allowed_tools, however it is started (again after an interruption, restored).
        self.is_concierge: Callable[[str], bool] = lambda _: False
        # The names of muxtower's MCP tools (set by the app): the concierge's guard allows those exactly.
        self.muxtower_tools: Callable[[], list[str]] | None = None
        self.stopping: StopEscalation | None = None  # set by the app: what follows a pane's close (`stopping.py`)
        # Set by the app (`Monitor.only_open`), blocking: whether the pane holds this root open alone (True),
        # beside another complete root (False), else None; and the evidence revision taken before that read.
        self.only_open: Callable[[SessionRecord, str], tuple[bool | None, int]] = lambda _record, _thread: (None, 0)
        self.names: SessionNames | None = None  # every name a session went by (`names.py`), set by the app
        self._launch_lock = threading.Lock()
        self._launching = 0
        self._launch_generation = 0

    def launch_generation(self) -> int | None:
        """Equal non-None values around a pane scan mean no launch overlapped it, even one already finished."""
        with self._launch_lock:
            return None if self._launching else self._launch_generation

    # --- views ---------------------------------------------------------------------------------

    def record(self, session_id: str) -> SessionRecord:
        record = self.repo.get(session_id)
        if record is None:
            raise NotFound(f"unknown session {session_id}")
        return record

    def runtime_of(self, record: SessionRecord) -> Runtime | None:
        return self.runtimes.get(record.runtime)

    def live_of(self, session_id: str) -> LiveSession:
        """In-memory state for a session; after a restart, seeded with the last hook state and persisted activity."""
        live = self.live.get(session_id)
        if live is None:
            fresh = LiveSession()
            raw = self.repo.load_hook_state(session_id)
            if record := self.repo.get(session_id):
                pane_threads.restore(fresh, record, self.transcript_key(record.runtime), raw)
            # One per session even when two threads ask at once (a hook, a link): its `writing` lock is shared.
            live = self.live.setdefault(session_id, fresh)
        return live

    def note_activity(self, session_id: str, at: datetime | None = None) -> None:
        """Records real activity (hook, owner input, state change) so timeline order survives restarts."""
        when = at or datetime.now(UTC)
        if (live := self.live.get(session_id)) is not None:
            live.updated_at = when
        self.repo.screen_activity(session_id, when)
        self.repo.note_activity(session_id, when)

    def effective(self, record: SessionRecord) -> Effective:
        live = self.live_of(record.id)
        if live.effective is None:
            live.effective = self._merge(record, live)
        return live.effective

    def _merge(self, record: SessionRecord, live: LiveSession) -> Effective:
        if live.conflict:
            return merge(None, None, time.monotonic())
        if live.multiple_threads:
            return merge(live.hook, None, time.monotonic())
        runtime = self.runtime_of(record)
        if runtime is None:
            return merge(
                live.hook,
                live.screen,
                time.monotonic(),
                linked=live.linked,
                async_questions=live.async_questions,
                dismissed_async_id=live.dismissed_async_question_id,
            )
        c = runtime.config
        return merge(
            live.hook,
            live.screen,
            time.monotonic(),
            c.busy_stale_seconds,
            c.busy_stale_hidden,
            live.linked,
            has_background_tasks=bool(live.background_tasks),
            background_keeps_busy=runtime.background_tasks_keep_busy(live.background_tasks),
            async_questions=live.async_questions,
            dismissed_async_id=live.dismissed_async_question_id,
        )

    def view(self, record: SessionRecord) -> Session:
        return session_view(self, record)

    def list(self) -> list[Session]:
        return [self.view(r) for r in self.repo.list()]

    def transcript_of(self, session_id: str) -> str | None:
        return self.live_of(session_id).transcript

    def get(self, session_id: str) -> Session:
        return self.view(self.record(session_id))

    # --- lifecycle -----------------------------------------------------------------------------

    def continuation_accounts(self, runtime: str) -> Accounts | None:
        """The daemon's own accounts, if this tmux server launches `runtime` with the same login as the
        daemon's own environment (else what they read would not be what a launch uses)."""
        expected = self.default_accounts.launch_env(runtime)
        return self.default_accounts if self.tmux.launch_env_matches(self.config.socket, expected) else None

    def account_infos(self) -> AccountInfos:
        return self.accounts.infos({name: rt.config for name, rt in self.runtimes.items()}) if self.accounts else []

    def transcript_key(self, runtime: str) -> str | None:
        """The format of a runtime's transcripts (its TOML's `transcript`); None: a runtime not known here."""
        found = self.runtimes.get(runtime)
        return found.config.transcript if found else None

    def resolve_runtime(self, name_or_binary: str) -> Runtime:
        for runtime in self.runtimes.values():
            if name_or_binary in (runtime.name, runtime.config.binary):
                return runtime
        known = ", ".join(sorted(self.runtimes))
        raise Invalid(f"unknown runtime {name_or_binary!r}; known: {known}")

    def create(
        self,
        request: CreateSession,
        *,
        continuation_source: str | None = None,
        remember_prefs: bool = False,
    ) -> Session:
        runtime = self.resolve_runtime(request.runtime)
        if continuation_source:
            accounts = self.continuation_accounts(runtime.name)
            machine = self.accounts.machine if self.accounts else "this machine"
            check_login(
                continuation_source,
                accounts.email(runtime.name) if accounts else None,
                accounts.login_label(runtime.name) if accounts else None,
                machine,
            )
        default_mode, default_args = self.launch_defaults(runtime.name)
        mode = request.permission_mode or default_mode
        model = normalize_model(runtime.config, request.model)
        effort = normalize_effort(runtime.config, request.effort)
        args = launch_args(runtime.config, mode, default_args, request.args, model=model, effort=effort)
        if request.resume is not None:
            if not runtime.config.resume:
                raise Invalid(f"{runtime.name} sessions cannot be resumed from here")
            args = [*args, *runtime.config.resume, request.resume]
        cwd = prepare_cwd(request.cwd or self.default_folder(), create=bool(request.create_cwd))
        created = self.launch(
            runtime,
            cwd,
            args,
            request.name,
            hooks=True,
            prompt=request.prompt,
            account_id=request.account_id,
            resume=request.resume,
        )
        if remember_prefs and self.launch_prefs is not None and (model is not None or effort is not None):
            self.launch_prefs.save(runtime.name, model=model, effort=effort)
        return created

    @staticmethod
    def concierge_runtime(runtime: Runtime, concierge: bool) -> Runtime:
        """The runtime a session is started with: for the concierge its launch fields are the shipped file's
        (`Runtime.for_concierge`), whatever an owner's runtime file says."""
        return runtime.for_concierge() if concierge else runtime

    @staticmethod
    def new_id() -> str:
        return uuid.uuid4().hex[:12]

    def start_concierge(
        self, session_id: str, runtime: str, cwd: str, name: str, args: Sequence[str], prompt: str | None
    ) -> Session:
        """The concierge's session (`concierge/lifecycle.py`): `args` as given, none of New sessions' defaults
        (`launch.mode`, `launch.args`: one there would reach it too), with its runtime's harness and its own
        session token, as any session. Internal: no route or tool starts one."""
        return self.launch(
            self.resolve_runtime(runtime), cwd, args, name, hooks=True, prompt=prompt, concierge_id=session_id
        )

    def _resume_binding(self, runtime: Runtime, agent: str, account_id: str | None) -> AccountBinding | None:
        matches = [
            record.account for record in self.repo.list() if record.runtime == runtime.name and record.agent_id == agent
        ]
        matches += self.archived_accounts(runtime.name, agent)
        distinct = {(match.id, match.root) if match else None: match for match in matches}
        if account_id is not None and distinct:
            distinct = {key: match for key, match in distinct.items() if match and match.id == account_id}
            if not distinct:
                raise Conflict(
                    "the selected account differs from the conversation's known account",
                    code=ConflictCode.ACCOUNT_MISMATCH,
                )
        if len(distinct) > 1:
            raise Conflict("this conversation ID is ambiguous across accounts", code=ConflictCode.ACCOUNT_MISMATCH)
        return next(iter(distinct.values()), None)

    def _launchable(
        self, runtime: Runtime, hooks: bool, again: SessionRecord | None, account_id: str | None,
        resume: str | None, saved_account: AccountBinding | None = None, verify_agent_id: str | None = None,
    ) -> tuple[AccountBinding | None, AgentHome | None]:  # fmt: skip
        """What `launch` checks before it starts anything: tmux and the binary here, the account and its login,
        the transcript a resume needs in the login folder it would use. Conflict: why it would not start."""
        if not self.tmux.installed():
            raise Conflict(f"{tmux_missing(False)} (it must be on the PATH muxtower runs with)")
        if not self.tmux.finds(self.config.socket, runtime.config.binary):
            raise Conflict(f"{runtime.config.binary} is not installed here (not on the PATH tmux runs agents with)")
        binding = None
        home = None
        known_ref = resume or verify_agent_id
        if hooks and self.accounts is not None:
            saved = (
                again.account
                if again
                else saved_account
                if saved_account is not None
                else self._resume_binding(runtime, known_ref, account_id)
                if known_ref
                else None
            )
            binding = self.accounts.resolve(runtime.config, account_id, saved)
            expected = self.accounts.default_check_env(runtime.config) if binding is None else None
            check_default = expected is not None and self.tmux.launch_env_matches(self.config.socket, expected)
            self.accounts.check(runtime.config, binding, check_default=check_default)
            home = self.accounts.home_for(runtime.config, binding)
            known_agent = again.agent_id if again else known_ref
            changed_default = again and again.launch_home and home and again.launch_home != str(home.root)
            if known_agent and home and (binding or known_ref or changed_default):
                if self.account_readers and not self.account_readers.transcript(home, known_agent):
                    scope = "its account folder" if binding else "the current Default login folder"
                    raise Conflict(f"the conversation transcript is missing from {scope}")
        elif account_id is not None or (again and again.account is not None) or saved_account is not None:
            raise Conflict("account selection is unavailable")
        return binding, home

    def preflight_resume(self, runtime_name: str, cwd: str, agent_id: str) -> str | None:
        """Blocking. Why `resume` of conversation `agent_id` in `cwd` would not start here (as `create` would
        launch it, on the Default login), else None; nothing is started (Continue in terminal checks this
        before it archives anything)."""
        try:
            runtime = self.resolve_runtime(runtime_name)
            folder = os.path.abspath(os.path.expanduser(cwd))
            if not os.path.isdir(folder):
                return f"its folder {folder} is not there"
            if not runtime.config.resume:
                return f"{runtime.name} sessions cannot be resumed from here"
            self._launchable(runtime, True, None, None, agent_id)
        except (Conflict, Invalid, NotFound, Unavailable) as exc:
            return str(exc)
        return None

    def launch(
        self, runtime: Runtime, cwd: str, args: Sequence[str], name: str | None, hooks: bool,
        again: SessionRecord | None = None, prompt: str | None = None, account_id: str | None = None,
        resume: str | None = None, concierge_id: str | None = None,
        keep_interrupted_busy: bool = False, fork_of: str | None = None,
        auto_approve: bool = False, saved_account: AccountBinding | None = None,
        verify_agent_id: str | None = None, preserve_args: bool = False,
    ) -> Session:  # fmt: skip
        """Starts the runtime's binary with `args` in a tmux session of its own; with its hooks, if it has
        them, reporting to this daemon. `again`: an interrupted session started again under its own id
        (its name, marks and team stay with it). The first prompt comes last, with the
        runtime's `prompt_args` or after `--` so an option taking several values cannot consume it.
        Conflict, with what the agent said, when it exits at once."""
        session_id = again.id if again else concierge_id or self.new_id()
        concierge = concierge_id is not None or self.is_concierge(session_id)
        runtime = self.concierge_runtime(runtime, concierge)
        binding, home = self._launchable(
            runtime, hooks, again, account_id, resume, saved_account=saved_account, verify_agent_id=verify_agent_id
        )
        hook_token = secrets.token_urlsafe(24)
        argv = [runtime.config.binary]
        # What marks the pane as muxtower's goes on tmux's command line; its secrets only into the launch file.
        env = {"MUXTOWER_SESSION_ID": session_id}
        secret = {HOOK_TOKEN_ENV: hook_token}
        if hooks:
            if runtime.config.hooks in FILE_HOOKS:
                secret.clear()
                write_private(self.hook_files / f"{session_id}.events", "")
                env["MUXTOWER_EVENT_DIR"] = str(self.hook_files)
            harnessed = harness(runtime.config.hooks)
            mcp = None if brings_mcp(args) else f"{self.config.local_url}/v1/mcp"
            allowed = guarded_tools(runtime, concierge, self.muxtower_tools)  # before anything starts
            if harnessed:
                url = f"{self.config.local_url}/v1/hooks/{harnessed.name}"
                launch = HookLaunch(session_id, hook_token, url, self.hook_files, mcp, allowed)
                argv += harnessed.launch_args(launch)
                if isinstance(harnessed, LaunchEnvironment):
                    secret = harnessed.launch_env(launch)
                    mcp = None  # The harness already chose which credentials to supply.
            if mcp and (harnessed or runtime.config.mcp_env):
                # An `mcp_env` value may carry the owner's own config (merged in): a secret too.
                secret.update(mcp_env(runtime.config, mcp, lambda key: self.tmux.inherited(self.config.socket, key)))
                secret[MCP_TOKEN_ENV] = session_token(session_id, hook_token)
        server = runtime.config.server if hooks else None  # an agent session's, not a login's
        password = None
        if server is not None:
            # New for every launch, a relaunch of this session too: never reused, so a listener that took the
            # port between the owner check and the connect is sent nothing that opens another server.
            password = secrets.token_urlsafe(32)
            secret[server.password_env] = password
            argv += server.args
        # Started again: its name, if it was given one (one taken from its folder is no name).
        given = (again.name if again.named or again.named_at else None) if again else name
        argv += named(runtime.config, given, args) if hooks else []  # an agent session's, not a login's
        argv += args
        if prompt:
            given_prompt = [arg.replace("{prompt}", prompt) for arg in runtime.config.prompt_args]
            argv += given_prompt or ["--", prompt]

        if binding is not None:
            argv = AccountLaunch.apply(runtime.config, binding, env, argv)
        tmux_session = f"mxt-{session_id[:8]}"
        self.sweep_leftovers()
        launch_file = self.launch_files.write(session_id, secret)
        with self._launch_lock:
            self._launching += 1
            self._launch_generation += 1
        try:
            try:
                pane = self.tmux.new_session(
                    self.config.socket, tmux_session, cwd, argv, env, DEFAULT_COLS, DEFAULT_ROWS, launch_file
                )
            except BaseException:
                self.launch_files.remove(launch_file)
                raise
            # Explicitly reopening an archive is new activity. Recovery retains the existing row.
            now = datetime.now(UTC)
            activity = (again.activity_at or again.last_active_at) if again and again.interrupted_at else now
            record = SessionRecord(
                id=session_id,
                name=again.name if again else name or os.path.basename(cwd.rstrip("/")) or cwd,
                runtime=runtime.name,
                cwd=cwd,
                source=SessionSource.LAUNCHED,
                pane=pane,
                tmux_session=tmux_session,
                hook_token_hash=_hash(hook_token),
                auto_approve=again.auto_approve
                if again
                else (auto_approve and bool(runtime.config.auto_approve_states)),
                created_at=again.created_at if again else now,
                activity_at=activity if again else None,
                last_active_at=activity if again else None,
                interrupted_busy=bool(again and keep_interrupted_busy and again.interrupted_busy),
                named=again.named if again else False,  # a name given at launch is no rename (`naming.py`)
                named_at=again.named_at if again else (now if name else None),
                launch_args=again.launch_args
                if (preserve_args and again is not None)
                else stored_options(list(args), runtime.config, again),
                agent_id=again.agent_id if again else resume,
                account=binding,
                launch_home=str(home.root) if home else None,
                server_id=self.tmux.server_id(self.config.socket),
                fork_of=again.fork_of if again else fork_of,
                fork_source_id=again.fork_source_id if again else (verify_agent_id if fork_of else None),
            )
            self.repo.upsert(record)
            if (said := self.tmux.started(pane)) is not None:
                self.launch_files.remove(launch_file)  # its wrapper may never have run
                if again is not None and again.interrupted_at:
                    self.repo.upsert(again)
                else:
                    self.repo.delete(session_id)
                if binding is not None:
                    raise Conflict(f"{runtime.config.binary} exited while starting account {binding.label}")
                raise Conflict(f"{runtime.config.binary} exited as it started:\n{said}")
        finally:
            with self._launch_lock:
                self._launching -= 1
        self.options_at[session_id] = now
        if self.names and name and not again:
            self.names.note(session_id, record.name, MUXTOWER)
        if again:  # what it was before it was interrupted is no more
            # A conflicting metadata upsert deliberately leaves activity alone. Only a successful
            # archive reopen advances it here, and never over a newer hook received during launch.
            self.repo.save_hook_state(session_id, None, now if not again.interrupted_at else None)
            self.live.pop(session_id, None)
            record = self.record(session_id)
        if password is not None and self.linker is not None:
            self.linker.launched(record, password)
        return self.view(record)

    def update(self, session_id: str, patch: UpdateSession) -> Session:
        record = self.record(session_id)
        if patch.name is not None:
            record.name = patch.name
            record.named, record.named_at = True, datetime.now(UTC)
            if self.names:
                self.names.note(session_id, patch.name, MUXTOWER, record.named_at)
        enabled_auto_approve = False
        if patch.auto_approve is not None:
            runtime = self.runtime_of(record)
            if patch.auto_approve and not (runtime and runtime.config.auto_approve_states):
                raise Invalid(f"runtime {record.runtime!r} has no auto-approvable states")
            enabled_auto_approve = patch.auto_approve and not record.auto_approve
            record.auto_approve = patch.auto_approve
        self.repo.upsert(record)
        if enabled_auto_approve:
            self.auto_approve_enabled(session_id)
        return self.view(record)

    def terminate(self, session_id: str) -> None:
        if self.record(session_id).interrupted_at:  # nothing runs: only its record goes
            self.forget(session_id)
            if self.segments is not None:
                self.segments.delete_session(session_id)
            return
        if self.record(session_id).source != SessionSource.LAUNCHED:
            raise Conflict("this session was not started by muxtower; stop it from its own terminal")
        self.close(session_id)
        if self.segments is not None:
            self.segments.delete_session(session_id)

    def close(self, session_id: str) -> None:
        """Ends the agent: muxtower's own tmux session, or the pane it was found running in. A runtime that
        escalates (`[stop]`) then has what the pane ran signalled in the background (`stopping.py`)."""
        record = self.record(session_id)
        if record.interrupted_at:  # its old pane id or session name may now belong to someone else
            self.forget(record.id)
            return
        closing = self._closing(record)
        if record.source == SessionSource.LAUNCHED:
            self.tmux.kill_session(record.pane.socket, record.tmux_session)
        else:
            self.tmux.kill_pane(record.pane)
        self.forget(record.id)
        if closing is not None and self.stopping is not None:
            self.stopping.after_close(closing)

    def sleep_pane(self, record: SessionRecord) -> None:
        """Persist the recovery information before closing just the verified pane, never its siblings."""
        from muxtower.sessions.exits import launched

        closing = self._closing(record)
        pane = self.tmux.pane_info(record.pane)
        if not pane or pane.dead or pane.attached or not launched(record, pane):
            raise Conflict("the session changed while preparing to sleep")
        record.sleeping = True
        self.interrupt(record)
        try:
            self.tmux.kill_pane(record.pane)
        finally:
            remaining = self.tmux.pane_info(record.pane)
            if remaining and not remaining.dead and launched(record, remaining):
                record.sleeping, record.interrupted_at = False, None
                self.repo.upsert(record)
                raise Conflict("the session is still running")
        if closing is not None and self.stopping is not None:
            self.stopping.after_close(closing)

    def _closing(self, record: SessionRecord) -> Closing | None:
        """What runs in its pane, read before it closes, when its runtime escalates."""
        runtime = self.runtime_of(record)
        stop = runtime.config.stop if runtime else None
        if self.stopping is None or stop is None or not stop.escalate:
            return None
        pane_pid = next(
            (
                p.pid
                for p in self.tmux.list_panes(record.pane.socket)
                if not p.dead and p.pane_id == record.pane.pane_id
            ),
            0,
        )
        binary = runtime.config.binary if runtime else ""
        return self.stopping.before_close(record.id, record.runtime, stop, pane_pid, binary)

    def _was_busy_before_interrupt(self, record: SessionRecord, raw_hook: str | None) -> bool:
        """Whether `record` was actively working right before it was interrupted (in memory or on disk)."""
        if record.interrupted_busy:
            return True
        if (live := self.live.get(record.id)) is not None and live.effective is not None:
            return live.effective.state == AgentState.BUSY
        if raw_hook:
            return HookState.load(raw_hook).state == AgentState.BUSY
        return False

    def interrupt(self, record: SessionRecord) -> None:
        """Its machine restarted under it: kept, with what starts it again, until resumed or removed."""
        raw_hook = self.repo.load_hook_state(record.id)
        live = self.live.get(record.id)
        record.interrupted_busy = self._was_busy_before_interrupt(record, raw_hook)
        record.last_active_at = _max_time(
            record.activity_at,
            record.last_active_at,
            live.updated_at if live else None,
            _hook_wall(raw_hook),
            record.created_at,
        )
        title = live.title if live else None
        origin = as_seen(record, title, live.title_origin) if live else None
        if title:
            resolved, _ = chosen(record, title, origin)
            if resolved:
                record.name = resolved
        elif not (record.named or record.named_at is not None) and self.names is not None:
            if fallback := self.names.latest_agent(record.id):
                record.name = fallback
        record.interrupted_at = datetime.now(UTC)
        if not record.agent_id and self.find_agent is not None:  # never linked: its store asked, to read and resume
            try:
                record.agent_id = self.find_agent(record)
            except Exception:  # kept interrupted all the same, without its conversation
                logger.exception("session %s: looking for its conversation", record.id)
        self.repo.upsert(record)
        self.live.pop(record.id, None)
        if self.linker is not None:
            self.linker.close(record.id)  # its link file stays: the session may be started again
        self.gone(record.id)

    def helper_transcript(self, record: SessionRecord, path: str | None) -> bool:
        kind = TRANSCRIPT_FORMATS.get(self.transcript_key(record.runtime) or "")
        return bool(path and kind and kind.parent and kind.parent(path) is not None)

    def know_agent(self, record: SessionRecord, transcript: str | None) -> None:
        """The agent's own id for its conversation, from its transcript's name: what resumes it."""
        if (agent := agent_id_of(transcript, self.transcript_key(record.runtime))) and agent != record.agent_id:
            if self.helper_transcript(record, transcript) or record.fork_source_id == agent:
                return
            self.remember_agent(record, agent)

    def remember_agent(self, record: SessionRecord, agent: str) -> None:
        """Keep the verified main id even when the rollout is temporarily unavailable."""
        if record.agent_id != agent:
            replaced, record.agent_id = record.agent_id, agent
            self.repo.upsert(record)
            # Each conversation it had stays the session's (a /clear, typed or Fresh start's): the one it replaces too.
            self.repo.note_agent_ids(record.id, [a for a in (replaced, agent) if a])

    def restore(self, record: SessionRecord, runtime: Runtime, hook_token: str | None, mcp: bool) -> None:
        """A session muxtower started whose record was lost while its agent ran on: kept again, its hooks
        (and MCP) wired to it again with the token its process holds, their files written anew."""
        if hook_token:
            record.hook_token_hash = _hash(hook_token)
            if harnessed := harness(runtime.config.hooks):
                url = f"{self.config.local_url}/v1/hooks/{harnessed.name}"
                mcp_url = f"{self.config.local_url}/v1/mcp" if mcp else None
                allowed = guarded_tools(runtime, self.is_concierge(record.id), self.muxtower_tools)
                harnessed.launch_args(HookLaunch(record.id, hook_token, url, self.hook_files, mcp_url, allowed))
        self.repo.upsert(record)

    def update_guard(self, session_id: str, allowed: tuple[str, ...]) -> tuple[Names, Names] | None:
        """A running session's guard file (`hooks/guard.py`) brought to `allowed` in place: written whole beside it
        at 0600 and moved over it (`write_private`), so the guard, which reads it on every call, finds the old list
        or the new one, never half a file or none. None when it holds them already; else the names added and
        removed."""
        path = guard_file(self.hook_files, session_id)
        before = read_guard(path)
        if before == list(allowed):
            return None
        write_private(path, guard_text(allowed))
        kept = set(before or ())
        return sorted(set(allowed) - kept), sorted(kept - set(allowed))

    def guard_of(self, session_id: str) -> Names | None:
        """What a session's guard file allows now (None: none, or unreadable)."""
        return read_guard(guard_file(self.hook_files, session_id))

    def forget(self, session_id: str) -> None:
        if self.linker is not None:
            self.linker.close(session_id)
        self.repo.delete(session_id)
        self.live.pop(session_id, None)
        self.options_at.pop(session_id, None)
        self.gone(session_id)
        self.forgotten(session_id)
        for hook_file in self.hook_files.glob(f"{session_id}.*"):
            hook_file.unlink(missing_ok=True)
        self.link_files.remove(session_id)

    # --- hooks ---------------------------------------------------------------------------------

    def sweep_leftovers(self) -> None:
        """Secrets a launch left on disk: launch files no wrapper read, and the temporary files of a hook file
        write that never finished (`hooks/relay.py` write_private), here and in the concierge's folder (its
        `mcp.json` holds its token), whether or not the concierge is on now. At the daemon's start and each launch."""
        self.launch_files.sweep()
        # A linked server's port and password (`sessions/link_files.py`): kept while its session is live or
        # interrupted, the rest removed.
        self.link_files.sweep({record.id for record in self.repo.list()})
        for folder in (self.hook_files, self.config.state_dir / CONCIERGE_FILES):
            if removed := sweep_private(folder, LAUNCH_FILE_MAX_AGE):
                logger.warning("removed %d unfinished private file writes in %s", removed, folder.name)

    @property
    def link_files(self) -> LinkFiles:
        """Where each linked pane's server port and password are kept (`sessions/link_files.py`)."""
        return LinkFiles(self.config.state_dir / "links")

    @property
    def launch_files(self) -> LaunchFiles:
        """Where a launch's secrets wait for its pane's wrapper (`sessions/launch_files.py`)."""
        return LaunchFiles(self.config.state_dir / "launch")

    @property
    def hook_files(self) -> Path:
        """Where harnesses keep the files they write for a session's hooks, named after its id."""
        return self.config.state_dir / "hooks"

    def holds_token(self, session_id: str, hook_token: str) -> bool:
        """Whether `hook_token` is the one this session was started with."""
        record = self.repo.get(session_id)
        if record is None or record.hook_token_hash is None:
            return False
        return secrets.compare_digest(record.hook_token_hash, _hash(hook_token))

    def apply_hook(self, session_id: str, hook_token: str, event: HookEvent) -> HookResult | None:
        """None for an ignored report that changed nothing."""
        record = self.repo.get(session_id)
        if record is None or record.hook_token_hash is None:
            raise NotFound("unknown session")
        if not secrets.compare_digest(record.hook_token_hash, _hash(hook_token)):
            raise Unauthorized("bad hook token", FailureKind.SESSION_TOKEN)
        # From here the token is the session's own: its agent outliving the session, or its other harness. The
        # same answers as before (fail2ban sees no change), marked as no guess.
        if record.interrupted_at is not None:
            raise Unauthorized("bad hook token", NotAGuess.STALE_OURS)
        runtime = self.runtime_of(record)
        key = runtime.config.hooks if runtime else None
        # A different harness would accept raw transcript_path without local validation.
        if isinstance(event, LocalReport):
            if record.source != SessionSource.LAUNCHED or record.interrupted_at is not None:
                raise Unauthorized("inactive hook session", NotAGuess.STALE_OURS)
            if event.harness != key or key not in FILE_HOOKS:
                raise Unauthorized("wrong hook harness", NotAGuess.STALE_OURS)
        elif key in FILE_HOOKS:
            raise Unauthorized("wrong hook harness", NotAGuess.STALE_OURS)
        live = self.live_of(session_id)
        if record.fork_source_id and (
            event.session_id == record.fork_source_id
            or agent_id_of(event.transcript_path, self.transcript_key(record.runtime)) == record.fork_source_id
        ):
            return None  # a start report from the conversation being copied cannot establish the new root
        result, seen = self._apply_hook(record, live, hook_token, event, None)
        # Outside the writer lock: the pane's open rollouts, read now; then everything checked again under it.
        # A root this session showed before may be a late report as well as a missed /resume back to it: only
        # its SessionStart (or a pending one's proof) returns there. A novel one is a missed /new.
        thread = event.session_id
        if seen is None or not thread or thread in self.repo.agent_ids_of(record.id):
            return result
        # Alone: it replaces the main. Beside another complete root: unknown, never a switch, until verified.
        # Conflict evidence that moved during a read asks for a fresh one, a bounded number of times.
        for _ in range(READ_ATTEMPTS):
            alone, evidence = self.only_open(record, thread)
            if alone is None:
                return result
            result, again = self._apply_hook(record, live, hook_token, event, (seen, alone, evidence))
            if again is None:
                return result
        return result  # still racing: withheld

    def _apply_hook(
        self,
        record: SessionRecord,
        live: LiveSession,
        hook_token: str,
        event: HookEvent,
        read: tuple[int, bool, int] | None,
    ) -> tuple[HookResult | None, int | None]:
        """The result, and for a report only the pane's open rollouts can settle, the identity revision it saw (a
        first pass) or that the read must be made again (`read`: that revision, whether its root was open alone or
        beside another, and the conflict evidence revision taken just before the read)."""
        session_id = record.id
        runtime = self.runtime_of(record)
        key = runtime.config.hooks if runtime else None
        hooks = harness(key)
        transcripts = self.transcript_key(record.runtime)
        with live.writing:
            if not self.holds_token(session_id, hook_token) or self.live.get(session_id) is not live:
                raise Unauthorized("expired hook session", NotAGuess.STALE_OURS)  # its token held a moment ago
            if read is not None and read[0] != live.revision:
                return None, None  # an identity changed since: the report is refused
            if read is not None and read[2] != live.evidence:
                return None, read[0]  # a conflict set, seen or resolved during the read: read again
            before = self.effective(record).state
            guarded, pending, main = live.multiple_threads, live.pending_start, live.main_thread
            sole = read[0] if read is not None and read[1] else None
            accepted = pane_threads.accept(live, record, transcripts, event, sole)
            started = accepted and event.hook_event_name == "SessionStart"
            if started or (live.main_thread, live.pending_start) != (main, pending):
                live.revision += 1
            if accepted and live.main_thread != main and live.main_thread:
                # At once, not at the next capture: a late report of a former root is then never novel.
                self.repo.note_agent_ids(session_id, [a for a in (main, live.main_thread) if a])
            if accepted and live.conflict and (started or live.main_thread != main):
                live.conflict = None  # its identity verified: an explicit start or a recovery
                live.effective = None
            if accepted is None and read is not None and not read[1] and event.session_id:
                live.evidence += 1  # fresh evidence of the conflict: a capture read before it cannot clear it
                if live.conflict == event.session_id:
                    return None, None
                live.conflict = event.session_id
                pane_threads.stamp(live, record)
                self._save_hook(session_id, live, False)
                self.refresh(record, live, before)
                return HookResult.GUARD_CHANGED, None
            if not accepted:
                if live.multiple_threads != guarded:
                    self.guard_pane(record, live)
                    self.refresh(record, live, before)
                    return HookResult.GUARD_CHANGED, None
                if live.pending_start != pending:
                    pane_threads.stamp(live, record)
                    self._save_hook(session_id, live, False)
                return None, live.revision if accepted is None and read is None else None
            if event.transcript_path:
                live.hook_transcript = event.transcript_path
            if runtime and runtime.config.submit and event.hook_event_name in runtime.config.submit.hook_events:
                if not live.conflict:  # the box typed into may have been the other thread's
                    self.prompt_submitted(session_id, event.prompt_text)
            if event.hook_event_name == "SessionStart" and self.fresh_starts is not None:
                self.fresh_starts.session_started(session_id, event)
            if isinstance(event, LocalReport) and record.account is None and record.launch_home is None:
                if event.hint is not None:
                    public = event.remember(self.hook_files / f"{record.id}.events", live.remembered_transcript)
                    if public is not None:
                        live.remembered_transcript = public
                        live.hook_transcript = public
            previous = live.hook
            live.hook = apply_event(live.hook, event, hooks.asking) if hooks else apply_event(live.hook, event)
            if live.hook is not None and live.hook.last_message:
                live.said(live.hook)
            active = (
                live.hook is not previous
                and event.hook_event_name not in ("SessionStart", "SessionEnd")
                and not (event.hook_event_name == "Notification" and event.notification_type == "idle_prompt")
            )
            pane_threads.stamp(live, record)
            self._save_hook(session_id, live, active)
            if live.hook is not None and live.hook.state == AgentState.BUSY and record.interrupted_busy:
                self.repo.set_interrupted_busy(session_id, False)

            return HookResult.ATTENTION if self.refresh(record, live, before) else HookResult.APPLIED, None

    def observe_threads(self, record: SessionRecord, live: LiveSession, pane: PaneInfo, side: bool) -> bool:
        """Under the writer lock. A tokenless guard lasts only for this particular pane process."""
        if record.hook_token_hash:
            if not side or live.multiple_threads:
                return False
            self.guard_pane(record, live)
            return True
        if not side and not live.adopted_guard:
            return False
        if not pane.pid or not record.server_id or pane.server_id != record.server_id:
            changed = side and not live.multiple_threads
            live.multiple_threads |= side
            return changed
        launch = pane_threads.generation(record, pane.pid)
        before = live.multiple_threads
        if side and live.adopted_guard != launch:
            state = HookState(AgentState.UNKNOWN, time.monotonic(), launch=launch, multiple_threads=True)
            self.repo.save_hook_state(record.id, state.dump())
            live.adopted_guard = launch
        live.multiple_threads = launch == live.adopted_guard
        return before != live.multiple_threads

    def resolve_conflict(self, record: SessionRecord, live: LiveSession) -> None:
        """Under the writer lock: the main alone open again, its identity verified."""
        live.conflict = live.effective = None
        live.evidence += 1
        pane_threads.stamp(live, record)
        self._save_hook(record.id, live, False)

    def guard_pane(self, record: SessionRecord, live: LiveSession) -> None:
        """Persist a newly observed attachment without advancing activity, under the writer lock."""
        live.multiple_threads = True
        pane_threads.stamp(live, record)
        self._save_hook(record.id, live, False)

    def discard_attachment(self, record: SessionRecord, live: LiveSession) -> None:
        """During reconciliation, retire an old side binding without recording it as a former main."""
        pane_threads.stamp(live, record)
        self._save_hook(record.id, live, False)
        record.agent_id = None
        self.repo.upsert(record)
        live.attached_id = None

    def _save_hook(self, session_id: str, live: LiveSession, active: bool) -> None:
        at = datetime.now(UTC) if active else None
        self.repo.save_hook_state(session_id, live.hook.dump() if live.hook else None, at)
        if at:
            live.advance(at)

    def apply_linked(self, session_id: str, event: LinkedEvent | None, *, resync: bool = False) -> bool | None:
        """What its pane's linked server said (`hooks/linked.py`); None withdraws it (the link is down). Whether
        the session entered an attention state; None when it is no session of ours."""
        record = self.repo.get(session_id)
        if record is None:
            return None
        live = self.live_of(session_id)
        with live.writing:
            before = self.effective(record).state
            live.hook = apply_linked(live.hook if live.linked else None, event)
            live.linked = event is not None
            if resync and live.hook is not None:  # what it said before the link was up: no turn ended now
                live.hook.replied_at = live.replied[1] if live.replied else None
            if live.hook is not None and live.hook.last_message:
                live.said(live.hook)
            self._save_hook(session_id, live, event is not None and not resync)
            return self.refresh(record, live, before)

    def clear_question_hook(self, session_id: str, *, before: float) -> None:
        """Clears a stale question hook after the owner's input dismissed the question dialog on screen."""
        record = self.repo.get(session_id)
        if record is None:
            return
        live = self.live_of(session_id)
        with live.writing:
            if live.hook is None or live.hook.state != AgentState.NEEDS_ANSWER or live.hook.at > before:
                return
            prev = self.effective(record).state
            live.hook = None
            self.repo.save_hook_state(session_id, None)
            self.refresh(record, live, prev)

    def refresh(self, record: SessionRecord, live: LiveSession, before: AgentState) -> bool:
        effective = self._merge(record, live)
        if effective.source == StateSource.STALE_HOOK and not live.shared and not live.main_thread:
            if live.effective is None or live.effective.source != StateSource.STALE_HOOK:
                self.repo.save_hook_state(record.id, None)
        live.effective = effective
        after = effective.state
        return after != before and after in ATTENTION_STATES
