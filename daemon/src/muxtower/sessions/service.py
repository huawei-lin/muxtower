"""Session lifecycle and views: create, list, rename, terminate, hook ingestion."""

from __future__ import annotations

import hashlib
import os
import secrets
import threading
import time
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from muxtower.agents.account_launch import AccountLaunch
from muxtower.agents.account_models import AccountBinding, AccountInfo
from muxtower.agents.account_readers import AccountReaders
from muxtower.agents.accounts import Accounts
from muxtower.agents.home import AgentHome
from muxtower.continuing.login import check_login
from muxtower.errors import Conflict, ConflictCode, Invalid, NotFound, Unauthorized, Unavailable
from muxtower.hooks.events import HookEvent, apply_event
from muxtower.hooks.harnesses import harness
from muxtower.hooks.ports import MCP_SERVER, MCP_TOKEN_ENV, HookLaunch
from muxtower.runtimes.models import ATTENTION_STATES, AgentState
from muxtower.runtimes.spec import Runtime, RuntimeConfig
from muxtower.sessions.interrupted import agent_id_of, launch_options
from muxtower.sessions.launch import launch_args, prepare_cwd
from muxtower.sessions.live import Effective, HookState, LiveSession, merge
from muxtower.sessions.models import CreateSession, Session, UpdateSession
from muxtower.sessions.names import MUXTOWER, SessionNames
from muxtower.sessions.ports import SessionRecord, SessionRepository, SessionSource
from muxtower.sessions.views import session_view
from muxtower.terminal.ports import TmuxPort

AccountInfos = list[AccountInfo]

DEFAULT_COLS, DEFAULT_ROWS = 120, 40


@dataclass(frozen=True)
class SessionConfig:
    socket: str
    adopt_sockets: list[str]
    local_url: str
    state_dir: Path


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _brings_mcp(args: Sequence[str]) -> bool:
    return any(a == "--mcp-config" or a.startswith("--mcp-config=") or f"mcp_servers.{MCP_SERVER}" in a for a in args)


def named(config: RuntimeConfig, name: str | None, args: Sequence[str]) -> list[str]:
    """The arguments that give the agent its name in muxtower (`RuntimeConfig.name_args`), unless `args`
    give it one (`name_options`, also as `--name=…`)."""
    if not name or not config.name_args or (args and not args[0].startswith("-")):
        return []  # nothing to give, or a subcommand (`claude auth login`), which takes no session name
    given = any(a in config.name_options or any(a.startswith(f"{o}=") for o in config.name_options) for a in args)
    return [] if given else [a.replace("{name}", name) for a in config.name_args]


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
        self.gone: Callable[[str], None] = lambda _: None  # it ended or was interrupted (writes/)
        self.auto_approve_enabled: Callable[[str], None] = lambda _: None  # auto-approve turned on (`approval/auto.py`)
        # its agent said a typed prompt went in (a runtime's `submit.hook_events`): `terminal/submit.py`
        self.prompt_submitted: Callable[[str], None] = lambda _: None
        # A runtime's default permission mode and arguments (`[launch]`), set by the app.
        self.launch_defaults: Callable[[str], tuple[str, list[str]]] = lambda _: ("agent", [])
        # Where a session given no folder starts (`[sessions] default_cwd`, read each time): home, unset.
        self.default_folder: Callable[[], str] = lambda: os.path.expanduser("~")
        self.names: SessionNames | None = None  # every name a session went by (`names.py`), set by the app
        self._launching_lock = threading.Lock()
        self._launching: set[str] = set()  # tmux_session names (`mxt-...`) between new_session and repo.upsert

    def is_launching(self, tmux_session: str) -> bool:
        """Whether `launch()` is currently creating `tmux_session` and has not yet persisted its record."""
        with self._launching_lock:
            return tmux_session in self._launching

    # --- views ---------------------------------------------------------------------------------

    def record(self, session_id: str) -> SessionRecord:
        record = self.repo.get(session_id)
        if record is None:
            raise NotFound(f"unknown session {session_id}")
        return record

    def runtime_of(self, record: SessionRecord) -> Runtime | None:
        return self.runtimes.get(record.runtime)

    def live_of(self, session_id: str) -> LiveSession:
        """In-memory state for a session; after a restart, seeded with the last hook state on disk."""
        live = self.live.get(session_id)
        if live is None:
            live = self.live[session_id] = LiveSession()
            raw = self.repo.load_hook_state(session_id)
            if raw:
                live.hook = HookState.load(raw)
                live.last_message = live.hook.last_message
                live.hook_transcript = live.hook.transcript_path
                live.hook_cwd = live.hook.cwd
                # Last active when its last hook fired, not when this daemon started.
                live.updated_at = datetime.now(UTC) - timedelta(seconds=time.monotonic() - live.hook.at)
        return live

    def effective(self, record: SessionRecord) -> Effective:
        live = self.live_of(record.id)
        if live.effective is None:
            live.effective = self._merge(record, live)
        return live.effective

    def _merge(self, record: SessionRecord, live: LiveSession) -> Effective:
        runtime = self.runtime_of(record)
        if runtime is None:
            return merge(live.hook, live.screen, time.monotonic())
        c = runtime.config
        return merge(
            live.hook,
            live.screen,
            time.monotonic(),
            c.busy_stale_seconds,
            c.busy_stale_hidden,
            has_background_tasks=bool(live.background_tasks),
            background_keeps_busy=bool(c.background_tasks and c.background_tasks.keeps_busy),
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

    def continuation_accounts(self) -> Accounts | None:
        expected = self.default_accounts.claude_launch_env()
        return self.default_accounts if self.tmux.launch_env_matches(self.config.socket, expected) else None

    def account_infos(self) -> AccountInfos:
        return self.accounts.infos({name: rt.config for name, rt in self.runtimes.items()}) if self.accounts else []

    def resolve_runtime(self, name_or_binary: str) -> Runtime:
        for runtime in self.runtimes.values():
            if name_or_binary in (runtime.name, runtime.config.binary):
                return runtime
        known = ", ".join(sorted(self.runtimes))
        raise Invalid(f"unknown runtime {name_or_binary!r}; known: {known}")

    def create(self, request: CreateSession, *, continuation_source: str | None = None) -> Session:
        runtime = self.resolve_runtime(request.runtime)
        if continuation_source:
            accounts = self.continuation_accounts()
            machine = self.accounts.machine if self.accounts else "this machine"
            check_login(
                continuation_source,
                accounts.claude_email() if accounts else None,
                accounts.claude_login_label() if accounts else None,
                machine,
            )
        default_mode, default_args = self.launch_defaults(runtime.name)
        mode = request.permission_mode or default_mode
        args = launch_args(runtime.config, mode, default_args, request.args)
        if request.resume is not None:
            if not runtime.config.resume:
                raise Invalid(f"{runtime.name} sessions cannot be resumed from here")
            args = [*args, *runtime.config.resume, request.resume]
        cwd = prepare_cwd(request.cwd or self.default_folder(), create=bool(request.create_cwd))
        return self.launch(
            runtime,
            cwd,
            args,
            request.name,
            hooks=True,
            prompt=request.prompt,
            account_id=request.account_id,
            resume=request.resume,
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
        resume: str | None,
    ) -> tuple[AccountBinding | None, AgentHome | None]:  # fmt: skip
        """What `launch` checks before it starts anything: tmux and the binary here, the account and its login,
        the transcript a resume needs in the login folder it would use. Conflict: why it would not start."""
        if not self.tmux.installed():
            raise Conflict(
                "tmux is not installed here (not on the PATH muxtower runs with): install it, "
                "e.g. `brew install tmux` on a Mac, and restart muxtower"
            )
        if not self.tmux.finds(self.config.socket, runtime.config.binary):
            raise Conflict(f"{runtime.config.binary} is not installed here (not on the PATH tmux runs agents with)")
        binding = None
        home = None
        if hooks and self.accounts is not None:
            saved = again.account if again else self._resume_binding(runtime, resume, account_id) if resume else None
            binding = self.accounts.resolve(runtime.config, account_id, saved)
            expected = self.accounts.default_check_env(runtime.config) if binding is None else None
            check_default = expected is not None and self.tmux.launch_env_matches(self.config.socket, expected)
            self.accounts.check(runtime.config, binding, check_default=check_default)
            home = self.accounts.home_for(runtime.config, binding)
            known_agent = again.agent_id if again else resume
            changed_default = again and again.launch_home and home and again.launch_home != str(home.root)
            if known_agent and home and (binding or resume or changed_default):
                if self.account_readers and not self.account_readers.transcript(home, known_agent):
                    scope = "its account folder" if binding else "the current Default login folder"
                    raise Conflict(f"the conversation transcript is missing from {scope}")
        elif account_id is not None or (again and again.account is not None):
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
        resume: str | None = None,
    ) -> Session:  # fmt: skip
        """Starts the runtime's binary with `args` in a tmux session of its own; with its hooks, if it has
        them, reporting to this daemon. `again`: an interrupted session started again under its own id
        (its name, marks and team stay with it). `prompt`: its first message, last, after `--`: an option
        that takes several values (Claude Code's `--mcp-config`) would take it for one more. Conflict, with
        what it said, when it exits at once."""
        binding, home = self._launchable(runtime, hooks, again, account_id, resume)
        session_id = again.id if again else uuid.uuid4().hex[:12]
        hook_token = secrets.token_urlsafe(24)
        argv = [runtime.config.binary]
        env = {"MUXTOWER_SESSION_ID": session_id, "MUXTOWER_HOOK_TOKEN": hook_token}
        if hooks and (harnessed := harness(runtime.config.hooks)):
            url = f"{self.config.local_url}/v1/hooks/{harnessed.name}"
            # muxtower's MCP too, reached as this session, unless its arguments bring their own (the concierge)
            mcp = None if _brings_mcp(args) else f"{self.config.local_url}/v1/mcp"
            launch = HookLaunch(session_id, hook_token, url, self.hook_files, mcp)
            argv += harnessed.launch_args(launch)
            env.update(harnessed.launch_env(launch))
            if mcp:
                env[MCP_TOKEN_ENV] = launch.mcp_token
        # Started again: its name, if it was given one (one taken from its folder is no name).
        given = (again.name if again.named or again.named_at else None) if again else name
        argv += named(runtime.config, given, args) if hooks else []  # an agent session's, not a login's
        argv += args
        if prompt:
            argv += [*runtime.config.prompt_args, prompt]

        if binding is not None:
            argv = AccountLaunch.apply(runtime.config, binding, env, argv)
        tmux_session = f"mxt-{session_id[:8]}"
        with self._launching_lock:
            self._launching.add(tmux_session)
        try:
            pane = self.tmux.new_session(self.config.socket, tmux_session, cwd, argv, env, DEFAULT_COLS, DEFAULT_ROWS)
            record = SessionRecord(
                id=session_id,
                name=again.name if again else name or os.path.basename(cwd.rstrip("/")) or cwd,
                runtime=runtime.name,
                cwd=cwd,
                source=SessionSource.LAUNCHED,
                pane=pane,
                tmux_session=tmux_session,
                hook_token_hash=_hash(hook_token),
                auto_approve=again.auto_approve if again else False,
                created_at=again.created_at if again else datetime.now(UTC),
                named=again.named if again else False,  # a name given at launch is no rename (`naming.py`)
                named_at=again.named_at if again else (datetime.now(UTC) if name else None),
                launch_args=again.launch_args if again else launch_options(list(args), runtime.config),
                agent_id=again.agent_id if again else resume,
                account=binding,
                launch_home=str(home.root) if home else None,
                server_id=self.tmux.server_id(self.config.socket),
            )
            self.repo.upsert(record)
        finally:
            with self._launching_lock:
                self._launching.discard(tmux_session)
        if (said := self.tmux.started(pane)) is not None:
            if again is not None and again.interrupted_at:
                self.repo.upsert(again)
            else:
                self.repo.delete(session_id)
            if binding is not None:
                raise Conflict(f"{runtime.config.binary} exited while starting account {binding.label}")
            raise Conflict(f"{runtime.config.binary} exited as it started:\n{said}")
        if self.names and name and not again:
            self.names.note(session_id, record.name, MUXTOWER)
        if again:  # what it was before it was interrupted is no more
            self.repo.save_hook_state(session_id, None)
            self.live.pop(session_id, None)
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
            return
        if self.record(session_id).source != SessionSource.LAUNCHED:
            raise Conflict("this session was not started by muxtower; stop it from its own terminal")
        self.close(session_id)

    def close(self, session_id: str) -> None:
        """Ends the agent: muxtower's own tmux session, or the pane it was found running in."""
        record = self.record(session_id)
        if record.source == SessionSource.LAUNCHED:
            self.tmux.kill_session(record.pane.socket, record.tmux_session)
        else:
            self.tmux.kill_pane(record.pane)
        self.forget(record.id)

    def interrupt(self, record: SessionRecord) -> None:
        """Its machine restarted under it: kept, with what starts it again, until resumed or removed."""
        record.interrupted_at = datetime.now(UTC)
        self.repo.upsert(record)
        self.live.pop(record.id, None)
        self.gone(record.id)

    def know_agent(self, record: SessionRecord, transcript: str | None) -> None:
        """The agent's own id for its conversation, from its transcript's name: what resumes it."""
        if (agent := agent_id_of(transcript)) and agent != record.agent_id:
            record.agent_id = agent
            self.repo.upsert(record)

    def restore(self, record: SessionRecord, runtime: Runtime, hook_token: str | None, mcp: bool) -> None:
        """A session muxtower started whose record was lost while its agent ran on: kept again, its hooks
        (and MCP) wired to it again with the token its process holds, their files written anew."""
        if hook_token:
            record.hook_token_hash = _hash(hook_token)
            if harnessed := harness(runtime.config.hooks):
                url = f"{self.config.local_url}/v1/hooks/{harnessed.name}"
                mcp_url = f"{self.config.local_url}/v1/mcp" if mcp else None
                harnessed.launch_args(HookLaunch(record.id, hook_token, url, self.hook_files, mcp_url))
        self.repo.upsert(record)

    def forget(self, session_id: str) -> None:
        self.repo.delete(session_id)
        self.live.pop(session_id, None)
        self.gone(session_id)
        for hook_file in self.hook_files.glob(f"{session_id}.*"):
            hook_file.unlink(missing_ok=True)

    # --- hooks ---------------------------------------------------------------------------------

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

    def apply_hook(self, session_id: str, hook_token: str, event: HookEvent) -> bool:
        """Returns True when the session entered an attention state."""
        record = self.repo.get(session_id)
        if record is None or record.hook_token_hash is None:
            raise NotFound("unknown session")
        if not self.holds_token(session_id, hook_token):
            raise Unauthorized("bad hook token")
        live = self.live_of(session_id)
        if event.transcript_path:
            live.hook_transcript = event.transcript_path
        if event.cwd:
            live.hook_cwd = event.cwd
        before = self.effective(record).state
        hooks = harness(runtime.config.hooks) if (runtime := self.runtime_of(record)) else None
        if runtime and runtime.config.submit and event.hook_event_name in runtime.config.submit.hook_events:
            self.prompt_submitted(session_id)
        live.hook = apply_event(live.hook, event, hooks.asking) if hooks else apply_event(live.hook, event)
        if live.hook is not None and live.hook.last_message:
            live.last_message = live.hook.last_message
        self.repo.save_hook_state(session_id, live.hook.dump() if live.hook else None)
        return self.refresh(record, live, before)

    def clear_question_hook(self, session_id: str, *, before: float) -> None:
        """Clears a stale question hook after the owner's input dismissed the question dialog on screen."""
        record = self.repo.get(session_id)
        if record is None:
            return
        live = self.live_of(session_id)
        if live.hook is None or live.hook.state != AgentState.NEEDS_ANSWER or live.hook.at > before:
            return
        prev = self.effective(record).state
        live.hook = None
        self.repo.save_hook_state(session_id, None)
        self.refresh(record, live, prev)

    def refresh(self, record: SessionRecord, live: LiveSession, before: AgentState) -> bool:
        effective = self._merge(record, live)
        if effective != live.effective:
            live.updated_at = datetime.now(UTC)
        live.effective = effective
        after = effective.state
        return after != before and after in ATTENTION_STATES
