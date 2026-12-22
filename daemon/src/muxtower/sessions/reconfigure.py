"""Reconfiguring a session's launch options (permission mode, model, effort, extra args) mid-session.

For a sleeping session, updates the saved launch options in place so the next wake applies them.
For a live launched session, restarts the agent in place under the same session ID, resuming its
conversation with the newly selected options while preserving name, project, role, auto-approve,
account, and fork lineage. Proxies transparently to joined nodes via `ask_node`."""

from __future__ import annotations

import dataclasses
import logging
import os
import threading
from collections.abc import Callable
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from muxtower.errors import Conflict
from muxtower.runtimes.models import AgentState
from muxtower.sessions.interrupted import RECOVERY_OPTIONS, user_launch_options
from muxtower.sessions.launch import AGENTS_OWN, effort_of, extra_args_of, launch_args, mode_of, model_of
from muxtower.sessions.models import ReconfigureSession, Session
from muxtower.sessions.ports import SessionSource
from muxtower.sessions.transcript_formats import agent_id_of

if TYPE_CHECKING:
    from muxtower.recovery.service import RecoveryService
    from muxtower.sessions.directory import SessionDirectory

logger = logging.getLogger("muxtower.reconfigure")


def _local_id(session_id: str) -> str:
    return session_id.rsplit("~", 1)[-1]


class ReconfigureService:
    def __init__(
        self,
        directory: SessionDirectory,
        recovery: RecoveryService | None = None,
        ask_node: Callable[[str, str, ReconfigureSession], Session] | None = None,
        node_online: Callable[[str], bool] = lambda _: False,
    ) -> None:
        self.directory = directory
        self.recovery = recovery
        self.ask_node = ask_node
        self.node_online = node_online
        self._lock = threading.Lock()

    def reconfigure(self, session_id: str, request: ReconfigureSession) -> Session:
        """Blocking. Applies new launch options to a launched or sleeping session."""
        view = self.directory.get(session_id)
        if view.node:
            if self.ask_node is None:
                raise Conflict(f"{session_id} runs on {view.node}, which this daemon cannot ask")
            if not self.node_online(view.node):
                raise Conflict(f"{view.node} is offline: change options once it is back")
            return self.ask_node(view.node, _local_id(session_id), request)
        return self._reconfigure_local(session_id, request)

    def _reconfigure_local(self, session_id: str, req: ReconfigureSession) -> Session:
        local = self.directory.local
        lock = self.directory.input_lock(session_id)
        with lock, self._lock:
            record = local.record(session_id)
            if record.source != SessionSource.LAUNCHED:
                raise Conflict("only sessions started by muxtower can change launch options")
            if local.is_concierge(record.id):
                raise Conflict("the concierge's launch options cannot be changed here")
            if record.interrupted_at is not None and not record.sleeping:
                raise Conflict("start this interrupted session again before changing its options")
            runtime = local.resolve_runtime(record.runtime)
            if not (runtime.config.permission_modes or runtime.config.model_args or runtime.config.effort_levels):
                raise Conflict(f"{runtime.config.display_label} has no configurable launch options")

            base = user_launch_options(list(record.launch_args or []), runtime.config)
            cur_mode = mode_of(base, runtime.config) or AGENTS_OWN
            cur_model = model_of(base, runtime.config) or AGENTS_OWN
            cur_effort = effort_of(base, runtime.config) or AGENTS_OWN
            cur_extra = extra_args_of(base, runtime.config)

            next_mode = cur_mode if req.permission_mode is None else req.permission_mode
            next_model = cur_model if req.model is None else req.model
            next_effort = cur_effort if req.effort is None else req.effort
            next_extra = cur_extra if req.args is None else user_launch_options(list(req.args), runtime.config)

            new_options = launch_args(
                runtime.config,
                next_mode,
                [],
                next_extra,
                model=next_model,
                effort=next_effort,
            )

            if record.sleeping:
                record.launch_args = new_options
                local.repo.upsert(record)
                return self.directory.get(session_id)

            live = local.live_of(record.id)
            if local._merge(record, live).state == AgentState.BUSY:
                raise Conflict("wait until the session finishes or interrupt it before changing launch options")

            if not os.path.isdir(record.cwd):
                raise Conflict(f"working folder no longer exists: {record.cwd}")

            agent_id = record.agent_id or live.linked_id or agent_id_of(live.transcript, runtime.config.transcript)
            if agent_id and self.recovery is not None:
                agent_id = self.recovery.resumability.main_agent(runtime.name, agent_id, record.account)
            if not agent_id and (record.conversed_at is not None or live.transcript is not None):
                raise Conflict("this session's conversation id is not known yet, so it cannot be restarted safely")
            if agent_id and not runtime.config.resume:
                raise Conflict(f"{runtime.config.display_label} sessions cannot be resumed with new options")
            if (
                agent_id
                and (policy := RECOVERY_OPTIONS.get(runtime.config.processes or ""))
                and not policy[1](agent_id)
            ):
                raise Conflict("invalid conversation id")

            full_args = (
                [*new_options, *runtime.config.resume, agent_id]
                if (agent_id and runtime.config.resume)
                else list(new_options)
            )
            now = datetime.now(UTC)
            again = dataclasses.replace(
                record,
                agent_id=agent_id,
                launch_args=new_options,
                interrupted_at=now,
                sleeping=False,
            )
            fallback = dataclasses.replace(again, launch_args=record.launch_args)

            closing = local._closing(record)
            local.tmux.kill_session(record.pane.socket, record.tmux_session)
            if closing is not None and local.stopping is not None:
                local.stopping.after_close(closing)

            try:
                local.launch(
                    runtime,
                    record.cwd,
                    full_args,
                    None,
                    hooks=True,
                    again=again,
                    saved_account=record.account,
                    preserve_args=True,
                )
            except Exception:
                # Preserve the session record with its prior valid options so the user can recover cleanly.
                local.repo.upsert(fallback)
                local.live.pop(record.id, None)
                raise

            logger.info(
                "reconfigured session %s (%s) with mode=%s model=%s effort=%s",
                record.id,
                runtime.name,
                next_mode,
                next_model,
                next_effort,
            )
            return self.directory.get(session_id)
