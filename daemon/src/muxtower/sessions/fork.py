"""Forking a session's conversation into a new independent session.

Two runtime mechanisms (declared in each runtime's TOML):
- Native CLI fork flags (`fork_args`, e.g. Claude Code `--resume {agent_id} --fork-session`,
  Codex `fork {agent_id}`, OpenCode `--session {agent_id} --fork`): launches a fresh tmux pane directly
  into the new branched conversation, leaving the parent session and its conversation untouched.
- TUI fork command (`fork_command`, e.g. Antigravity `/fork` paired with `resume = ["--conversation"]`):
  launches a fresh tmux pane resuming the parent's conversation ID, waits until its prompt is idle, sends
  `fork_command` to branch in place into a new conversation ID, and only then delivers any initial prompt.
  While that switch is pending, `is_parent_agent` keeps the child from claiming the parent's conversation ID.

Works for local live sessions (launched or adopted), local archived sessions (the parent stays archived),
and sessions running on joined nodes (proxied via `ask_node`)."""

from __future__ import annotations

import logging
import os
import threading
import time
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from muxtower.agents.account_models import AccountBinding
from muxtower.errors import Conflict, Invalid
from muxtower.recovery.resumable import relaunch_of
from muxtower.runtimes.models import AgentState
from muxtower.runtimes.spec import ANSI, Runtime, RuntimeConfig
from muxtower.sessions.interrupted import RECOVERY_OPTIONS, launch_options
from muxtower.sessions.launch import find, launch_args
from muxtower.sessions.models import ForkSession, Session
from muxtower.sessions.transcript_formats import agent_id_of
from muxtower.terminal.models import SendInput

if TYPE_CHECKING:
    from muxtower.recovery.service import RecoveryService
    from muxtower.sessions.archive import SessionArchive
    from muxtower.sessions.directory import SessionDirectory
    from muxtower.teams.service import TeamService

logger = logging.getLogger("muxtower.fork")

FORK_SUFFIX = " (fork)"
MAX_NAME_CHARS = 80
TUI_READY_SECONDS = 30.0
TUI_FORK_SECONDS = 15.0
TUI_POLL_SECONDS = 0.25


def _local_id(session_id: str) -> str:
    return session_id.rsplit("~", 1)[-1]


def fork_name(parent_name: str) -> str:
    """Derives a default display name for a forked session within the 80-char SessionName limit."""
    cleaned = " ".join(parent_name.split()).strip() or "session"
    if cleaned.endswith(FORK_SUFFIX):
        return cleaned[:MAX_NAME_CHARS]
    keep = MAX_NAME_CHARS - len(FORK_SUFFIX)
    return f"{cleaned[:keep].rstrip()}{FORK_SUFFIX}"


def strip_permission_modes(args: list[str], config: RuntimeConfig) -> list[str]:
    """Removes any permission-mode flag sequences from `args` before applying an explicit mode override."""
    tokens = list(args)
    for mode in sorted(config.permission_modes, key=lambda m: len(m.args), reverse=True):
        seq = mode.args
        n = len(seq)
        if not n:
            continue
        out: list[str] = []
        i = 0
        while i < len(tokens):
            if tokens[i : i + n] == seq:
                i += n
            else:
                out.append(tokens[i])
                i += 1
        tokens = out
    return tokens


def _resolve_cwd(raw: str) -> str:
    cwd = os.path.abspath(os.path.expanduser(raw))
    if not os.path.isdir(cwd):
        raise Invalid(f"not a directory: {cwd}")
    return cwd


class ForkService:
    def __init__(
        self,
        directory: SessionDirectory,
        archive: SessionArchive | None = None,
        recovery: RecoveryService | None = None,
        teams: TeamService | None = None,
        ask_node: Callable[[str, str, ForkSession], Session] | None = None,
        node_online: Callable[[str], bool] = lambda _: False,
        publish: Callable[[str, Any], None] = lambda _topic, _payload: None,
    ) -> None:
        self.directory = directory
        self.archive = archive
        self.recovery = recovery
        self.teams = teams
        self.ask_node = ask_node
        self.node_online = node_online
        self.publish = publish
        self.send_input: Callable[[str, SendInput], None] = directory.send_input
        self.poll_seconds: float = TUI_POLL_SECONDS
        self.ready_seconds: float = TUI_READY_SECONDS
        self.fork_seconds: float = TUI_FORK_SECONDS
        self._lock = threading.Lock()
        self._pending: dict[str, str] = {}  # child session_id -> parent agent_id while TUI fork_command runs
        self._stop = threading.Event()

    def close(self) -> None:
        self._stop.set()

    def is_parent_agent(self, session_id: str, agent_id: str) -> bool:
        """True while `session_id` is completing a TUI `fork_command` and still temporarily holds its parent's id."""
        with self._lock:
            return self._pending.get(session_id) == agent_id

    def fork(self, session_id: str, request: ForkSession | None = None) -> Session:
        """Blocking. Creates a new independent session branched from `session_id`'s conversation."""
        req = request or ForkSession()
        view = self.directory.get(session_id)
        if view.node:
            if self.ask_node is None:
                raise Conflict(f"{session_id} runs on {view.node}, which this daemon cannot ask")
            if not self.node_online(view.node):
                raise Conflict(f"{view.node} is offline: fork it once it is back")
            created = self.ask_node(view.node, _local_id(session_id), req)
            self._inherit_project(view, created.id)
            return self.directory.get(created.id)
        created = self._fork_local(session_id, view, req)
        self._inherit_project(view, created.id)
        return self.directory.get(created.id)

    def _inherit_project(self, parent: Session, child_id: str) -> None:
        if self.teams is not None and parent.project_source == "set" and parent.project:
            try:
                self.teams.join(child_id, parent.project)
            except Exception:  # noqa: BLE001 - the forked session is already running
                logger.exception(
                    "session %s: could not inherit project %s from %s", child_id, parent.project, parent.id
                )

    def _fork_local(self, session_id: str, parent_view: Session, req: ForkSession) -> Session:
        local = self.directory.local
        archived_rec = self.archive.record(session_id) if self.archive is not None else None
        if archived_rec is not None:
            archived_view = Session.model_validate_json(archived_rec.session)
            runtime = local.resolve_runtime(archived_view.runtime)
            kept = relaunch_of(archived_rec)
            agent_id = (
                self.recovery.resumability.agent_of(archived_rec, archived_view)
                if self.recovery is not None
                else kept.get("agent_id")
            )
            account = AccountBinding.model_validate(kept["account"]) if kept.get("account") else None
            saved_args: list[str] | None = kept.get("launch_args")
            parent_cwd = archived_view.cwd
            parent_name = archived_view.name
            parent_auto_approve = bool(kept.get("auto_approve"))
        else:
            record = local.repo.get(session_id)
            if record is None:
                label = parent_view.runtime_label or parent_view.runtime
                raise Conflict(f"{label} session cannot be forked from here")
            if local.is_concierge(record.id):
                raise Conflict("the concierge cannot be forked")
            runtime = local.resolve_runtime(record.runtime)
            live = local.live_of(record.id)
            agent_id = record.agent_id or live.linked_id or agent_id_of(live.transcript, runtime.config.transcript)
            account = record.account
            saved_args = record.launch_args
            parent_cwd = record.cwd
            parent_name = parent_view.name
            parent_auto_approve = record.auto_approve

        if not runtime.config.can_fork:
            raise Conflict(f"{runtime.config.display_label} sessions cannot be forked")
        if agent_id and self.recovery is not None:
            agent_id = self.recovery.resumability.main_agent(runtime.name, agent_id, account)
        if not agent_id:
            raise Conflict("this session has no conversation to fork yet")
        if (policy := RECOVERY_OPTIONS.get(runtime.config.processes or "")) and not policy[1](agent_id):
            raise Conflict("invalid conversation id")

        if saved_args is not None:
            base_options = launch_options(list(saved_args), runtime.config)
        else:
            default_mode, default_args = local.launch_defaults(runtime.name)
            base_options = launch_args(runtime.config, default_mode, default_args, [])

        if req.permission_mode is not None:
            chosen_mode = find(runtime.config, req.permission_mode)
            base_options = [
                *(chosen_mode.args if chosen_mode else []),
                *strip_permission_modes(base_options, runtime.config),
            ]

        cwd = _resolve_cwd(req.cwd or parent_cwd or local.default_folder())
        chosen_name = req.name or fork_name(parent_name)

        if runtime.config.fork_args:
            fork_tokens = [token.replace("{agent_id}", agent_id) for token in runtime.config.fork_args]
            args = [*base_options, *fork_tokens]
            return local.launch(
                runtime,
                cwd,
                args,
                chosen_name,
                hooks=True,
                prompt=req.prompt,
                saved_account=account,
                verify_agent_id=agent_id,
                fork_of=session_id,
                auto_approve=parent_auto_approve,
            )

        assert runtime.config.fork_command is not None
        args = [*base_options, *runtime.config.resume, agent_id]
        created = local.launch(
            runtime,
            cwd,
            args,
            chosen_name,
            hooks=True,
            prompt=None,
            saved_account=account,
            verify_agent_id=agent_id,
            fork_of=session_id,
            auto_approve=parent_auto_approve,
        )
        self._schedule_tui_fork(created.id, runtime, agent_id, runtime.config.fork_command, req.prompt)
        return created

    def _schedule_tui_fork(
        self, child_id: str, runtime: Runtime, parent_agent_id: str, command: str, prompt: str | None
    ) -> None:
        with self._lock:
            self._pending[child_id] = parent_agent_id
        thread = threading.Thread(
            target=self._complete_tui_fork,
            args=(child_id, runtime, parent_agent_id, command, prompt),
            name=f"fork-{child_id[:8]}",
            daemon=True,
        )
        thread.start()

    def _pane_screen(self, session_id: str) -> str | None:
        record = self.directory.local.repo.get(session_id)
        if record is None or record.interrupted_at is not None:
            return None
        try:
            raw = self.directory.local.tmux.capture(record.pane, history=0)
        except Exception:  # noqa: BLE001 - pane closed or unavailable
            return None
        return None if raw is None else ANSI.sub("", raw)

    def _detected_agent_id(self, session_id: str, runtime: Runtime) -> str | None:
        local = self.directory.local
        record = local.repo.get(session_id)
        if record is None:
            return None
        if record.agent_id and record.agent_id != self._pending.get(session_id):
            return record.agent_id
        live = local.live.get(session_id)
        if live is not None:
            if live.linked_id:
                return live.linked_id
            if aid := agent_id_of(live.transcript, runtime.config.transcript):
                return aid
        return None

    def _complete_tui_fork(
        self, child_id: str, runtime: Runtime, parent_agent_id: str, command: str, prompt: str | None
    ) -> None:
        try:
            if not self._wait_idle(child_id, runtime, self.ready_seconds):
                logger.warning("fork %s: pane did not reach idle prompt in time for %s", child_id, command)
                return
            try:
                self.send_input(child_id, SendInput(text=command, enter=True))
            except Exception as exc:  # noqa: BLE001
                logger.warning("fork %s: could not send %s: %s", child_id, command, exc)
                return
            if not self._wait_forked(child_id, runtime, parent_agent_id, self.fork_seconds):
                logger.warning("fork %s: %s did not confirm a new conversation in time", child_id, command)
                return
        finally:
            with self._lock:
                self._pending.pop(child_id, None)
            self.publish("sessions", None)

        if prompt:
            if self._wait_idle(child_id, runtime, 10.0):
                try:
                    self.send_input(child_id, SendInput(text=prompt, enter=True))
                except Exception as exc:  # noqa: BLE001
                    logger.warning("fork %s: could not send initial prompt after fork: %s", child_id, exc)

    def _wait_idle(self, session_id: str, runtime: Runtime, timeout: float) -> bool:
        deadline = time.monotonic() + timeout
        while not self._stop.is_set() and time.monotonic() < deadline:
            plain = self._pane_screen(session_id)
            if plain is None:
                return False
            cls = runtime.classify(plain)
            if cls.state == AgentState.IDLE and not cls.box_missing:
                return True
            self._stop.wait(self.poll_seconds)
        return False

    def _wait_forked(self, session_id: str, runtime: Runtime, parent_agent_id: str, timeout: float) -> bool:
        deadline = time.monotonic() + timeout
        while not self._stop.is_set() and time.monotonic() < deadline:
            plain = self._pane_screen(session_id)
            if plain is None:
                return False
            detected = self._detected_agent_id(session_id, runtime)
            if detected and detected != parent_agent_id:
                return True
            if "forked conversation" in plain.lower():
                cls = runtime.classify(plain)
                if cls.state == AgentState.IDLE and not cls.box_missing:
                    return True
            self._stop.wait(self.poll_seconds)
        return False
