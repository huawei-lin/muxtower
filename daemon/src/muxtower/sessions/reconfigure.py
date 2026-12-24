"""Reconfiguring a session's launch options or switching its runtime in place mid-session.

Same-runtime reconfigure:
- For a sleeping session, updates the saved launch options in place so the next wake applies them.
- For a live launched session, restarts the agent in place under the same session ID, resuming its
  conversation with the newly selected options while preserving name, project, role, auto-approve,
  account, and fork lineage.

Cross-runtime switch (`request.runtime != record.runtime`):
- Freezes the outgoing runtime's transcript slice `(start_seq, end_seq]` in `session_segments`.
- When switching back to a runtime used earlier in the same session whose thread is still resumable,
  resumes that earlier thread natively (`start_seq = prev.end_seq`) and hands off only the delta
  segments since that runtime last ran.
- Otherwise starts a fresh thread on the target runtime and hands off the full prior history.
- Delivers the tiered handoff package (full verbatim within budget, or structured summary + recent
  verbatim + full verbatim Markdown archive file) immediately in a background thread once the new
  pane reaches an idle prompt, while hiding the internal handoff turn behind a clean `switch` divider.

Proxies transparently to joined nodes via `ask_node`."""

from __future__ import annotations

import dataclasses
import logging
import os
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from muxtower.claude_conversation import MAX_ITEMS
from muxtower.errors import Conflict
from muxtower.runtimes.models import AgentState
from muxtower.runtimes.spec import ANSI, Runtime
from muxtower.sessions.handoff import (
    HandoffSourceSegment,
    build_handoff_package,
    count_real_turns,
)
from muxtower.sessions.interrupted import RECOVERY_OPTIONS, user_launch_options
from muxtower.sessions.launch import AGENTS_OWN, effort_of, extra_args_of, launch_args, mode_of, model_of
from muxtower.sessions.models import ConversationItem, ConversationNews, ReconfigureSession, Session
from muxtower.sessions.ports import SessionRecord, SessionSource
from muxtower.sessions.segments import (
    HandoffMode,
    HandoffStatus,
    SessionSegment,
    SessionSegmentStore,
)
from muxtower.sessions.stitched import (
    read_segment_raw_items,
    read_transcript_slice,
    stitched_thread,
    switch_divider_item,
)
from muxtower.sessions.transcript_formats import TRANSCRIPT_FORMATS, agent_id_of
from muxtower.terminal.models import SendInput

if TYPE_CHECKING:
    from muxtower.recovery.service import RecoveryService
    from muxtower.sessions.directory import SessionDirectory
    from muxtower.summaries.ports import Summarizer

logger = logging.getLogger("muxtower.reconfigure")

HANDOFF_READY_SECONDS = 45.0
HANDOFF_ACK_SECONDS = 45.0
HANDOFF_POLL_SECONDS = 0.25


def _local_id(session_id: str) -> str:
    return session_id.rsplit("~", 1)[-1]


class ReconfigureService:
    def __init__(
        self,
        directory: SessionDirectory,
        recovery: RecoveryService | None = None,
        ask_node: Callable[[str, str, ReconfigureSession], Session] | None = None,
        node_online: Callable[[str], bool] = lambda _: False,
        segments: SessionSegmentStore | None = None,
        handoff_dir: Path | None = None,
        summarizer: Callable[[], Summarizer | None] | None = None,
        publish: Callable[[str, Any], None] = lambda _topic, _payload: None,
    ) -> None:
        self.directory = directory
        self.recovery = recovery
        self.ask_node = ask_node
        self.node_online = node_online
        self.segments = segments
        self.handoff_dir = handoff_dir
        self.summarizer = summarizer
        self.publish = publish
        self.send_input: Callable[[str, SendInput], None] = lambda sid, body: directory.send_input(sid, body, push=True)
        self.ready_seconds: float = HANDOFF_READY_SECONDS
        self.ack_seconds: float = HANDOFF_ACK_SECONDS
        self.poll_seconds: float = HANDOFF_POLL_SECONDS
        self._lock = threading.Lock()
        self._stop = threading.Event()

    def close(self) -> None:
        self._stop.set()

    def reconfigure(self, session_id: str, request: ReconfigureSession) -> Session:
        """Blocking. Applies new launch options or switches runtime for a launched or sleeping session."""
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

            current_runtime = local.resolve_runtime(record.runtime)
            target_runtime = local.resolve_runtime(req.runtime) if req.runtime is not None else current_runtime

            if target_runtime.name != current_runtime.name:
                return self._switch_runtime_locked(record, current_runtime, target_runtime, req)

            return self._reconfigure_same_runtime_locked(record, current_runtime, req)

    def _reconfigure_same_runtime_locked(
        self, record: SessionRecord, runtime: Runtime, req: ReconfigureSession
    ) -> Session:
        local = self.directory.local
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
            local.options_at[record.id] = datetime.now(UTC)
            if self.segments is not None:
                self.segments.update_active_ref(record.id, launch_args=new_options)
            return self.directory.get(record.id)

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
        if agent_id and (policy := RECOVERY_OPTIONS.get(runtime.config.processes or "")) and not policy[1](agent_id):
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

        if self.segments is not None:
            self.segments.update_active_ref(record.id, agent_id=agent_id, launch_args=new_options)

        logger.info(
            "reconfigured session %s (%s) with mode=%s model=%s effort=%s",
            record.id,
            runtime.name,
            next_mode,
            next_model,
            next_effort,
        )
        return self.directory.get(record.id)

    # --- cross-agent switching ----------------------------------------------------------------

    def _current_transcript_and_items(
        self, record: SessionRecord, runtime: Runtime, active_seg: SessionSegment | None
    ) -> tuple[str | None, str | None, list[ConversationItem], int]:
        """Snapshots the outgoing segment's `(agent_id, transcript_path, raw_items, end_seq)` before shutdown."""
        local = self.directory.local
        key = runtime.config.transcript
        start_seq = active_seg.start_seq if active_seg else 0

        if record.sleeping:
            agent_id = record.agent_id
            path = self.directory.interrupted_transcript(record.id) or self.directory.stored_locator(
                record.id, runtime.name
            )
            if not path and active_seg and active_seg.transcript_path:
                path = active_seg.transcript_path
            raw = read_transcript_slice(path, key, start_seq=start_seq) if path else []
            end_seq = max((i.seq for i in raw), default=start_seq)
            return agent_id, path, raw, end_seq

        live = local.live_of(record.id)
        agent_id = record.agent_id or live.linked_id or agent_id_of(live.transcript, key)
        if agent_id and self.recovery is not None:
            agent_id = self.recovery.resumability.main_agent(runtime.name, agent_id, record.account)

        path = live.transcript
        if not path and agent_id:
            kind = TRANSCRIPT_FORMATS.get(key or "")
            if kind is not None and kind.locate is not None:
                path = kind.locate(agent_id)
            elif self.recovery is not None:
                path = self.recovery.resumability.transcript_for(agent_id, record.account)
        if not path and active_seg and active_seg.transcript_path:
            path = active_seg.transcript_path

        raw_items: list[ConversationItem] = []
        if local.linker is not None and (linked := local.linker.conversation(record.id, 0, MAX_ITEMS)) is not None:
            raw_items = [i for i in linked.items if i.seq > start_seq]
        elif path:
            raw_items = read_transcript_slice(path, key, start_seq=start_seq)

        end_seq = max((i.seq for i in raw_items), default=start_seq)
        return agent_id, path, raw_items, end_seq

    def _can_resume_segment(self, seg: SessionSegment, target: Runtime) -> bool:
        """Whether a previously closed segment on `target` can still be natively resumed."""
        if not seg.agent_id or not target.config.resume:
            return False
        if (policy := RECOVERY_OPTIONS.get(target.config.processes or "")) and not policy[1](seg.agent_id):
            return False
        key = target.config.transcript
        kind = TRANSCRIPT_FORMATS.get(key or "")
        if kind is not None and kind.store is not None:
            locator = seg.transcript_path or (kind.locate(seg.agent_id) if kind.locate else None)
            if not locator:
                return False
            return kind.exists(locator) if kind.exists else True
        if seg.transcript_path and os.path.isfile(seg.transcript_path):
            return True
        if self.recovery is not None:
            found = self.recovery.resumability.transcript_for(seg.agent_id, seg.account)
            return bool(found and os.path.isfile(found))
        return True  # allow resuming in unit tests / mocks where transcript files may not exist yet

    def _target_launch_options(
        self, target: Runtime, req: ReconfigureSession, prev_target: SessionSegment | None
    ) -> list[str]:
        local = self.directory.local
        if prev_target is not None and prev_target.launch_args is not None:
            base = user_launch_options(list(prev_target.launch_args), target.config)
            cur_mode = mode_of(base, target.config) or AGENTS_OWN
            cur_model = model_of(base, target.config) or AGENTS_OWN
            cur_effort = effort_of(base, target.config) or AGENTS_OWN
            cur_extra = extra_args_of(base, target.config)
        else:
            default_mode, default_args = local.launch_defaults(target.name)
            cur_mode = default_mode or AGENTS_OWN
            cur_model = AGENTS_OWN
            cur_effort = AGENTS_OWN
            cur_extra = list(default_args)

        next_mode = cur_mode if req.permission_mode is None else req.permission_mode
        next_model = cur_model if req.model is None else req.model
        next_effort = cur_effort if req.effort is None else req.effort
        next_extra = cur_extra if req.args is None else user_launch_options(list(req.args), target.config)

        return launch_args(
            target.config,
            next_mode if target.config.permission_modes else None,
            [],
            next_extra,
            model=next_model if target.config.model_args else None,
            effort=next_effort if target.config.effort_levels else None,
        )

    def _switch_runtime_locked(
        self,
        record: SessionRecord,
        current_rt: Runtime,
        target_rt: Runtime,
        req: ReconfigureSession,
    ) -> Session:
        if self.segments is None:
            raise Conflict("switching runtimes is unavailable on this daemon")

        local = self.directory.local
        active_seg = self.segments.active(record.id)
        if active_seg is not None and active_seg.handoff_status == "syncing":
            raise Conflict("wait for the current agent switch to finish syncing context")

        if not record.sleeping:
            live = local.live_of(record.id)
            if local._merge(record, live).state == AgentState.BUSY:
                raise Conflict("wait until the session finishes or interrupt it before switching agents")

        if not os.path.isdir(record.cwd):
            raise Conflict(f"working folder no longer exists: {record.cwd}")

        # Determine if we can natively resume a prior segment on `target_rt` ("switch over and switch back").
        prev_target = self.segments.latest_for_runtime(record.id, target_rt.name)
        resuming_prev = prev_target is not None and self._can_resume_segment(prev_target, target_rt)
        resume_agent_id = prev_target.agent_id if (resuming_prev and prev_target is not None) else None
        opening_start_seq = (prev_target.end_seq or 0) if (resuming_prev and prev_target is not None) else 0
        target_account = prev_target.account if (resuming_prev and prev_target is not None) else None
        opening_transcript_path = prev_target.transcript_path if (resuming_prev and prev_target is not None) else None

        # Preflight target launchability BEFORE stopping the outgoing agent pane.
        # If resuming a prior thread fails preflight (e.g. its transcript was deleted from the account folder),
        # degrade gracefully to a fresh launch with a full handoff rather than blocking the switch.
        if not record.sleeping:
            if resuming_prev and resume_agent_id is not None:
                probe_resume = dataclasses.replace(
                    record,
                    runtime=target_rt.name,
                    agent_id=resume_agent_id,
                    account=target_account,
                    launch_home=None,
                )
                try:
                    local._launchable(
                        target_rt, True, probe_resume, None, resume_agent_id, saved_account=target_account
                    )
                except Conflict as exc:
                    logger.info(
                        "session %s: prior %s thread %s not resumable (%s); starting fresh with full handoff",
                        record.id,
                        target_rt.name,
                        resume_agent_id,
                        exc,
                    )
                    resuming_prev = False
                    resume_agent_id = None
                    opening_start_seq = 0
                    target_account = None
                    opening_transcript_path = None
            if not resuming_prev:
                probe_fresh = dataclasses.replace(
                    record,
                    runtime=target_rt.name,
                    agent_id=None,
                    account=None,
                    launch_home=None,
                )
                local._launchable(target_rt, True, probe_fresh, None, None, saved_account=None)

        new_options = self._target_launch_options(target_rt, req, prev_target if resuming_prev else None)
        full_args = (
            [*new_options, *target_rt.config.resume, resume_agent_id]
            if (resume_agent_id and target_rt.config.resume)
            else list(new_options)
        )

        # Snapshot outgoing segment items & seq BEFORE killing the old pane.
        closing_agent_id, closing_path, closing_items, closing_end_seq = self._current_transcript_and_items(
            record, current_rt, active_seg
        )
        prior_segments = self.segments.list(record.id)
        closing_index = active_seg.segment_index if active_seg else 0

        # Collect segments to hand off: delta since `prev_target` when resuming, else full session history.
        handoff_sources: list[HandoffSourceSegment] = []
        if resuming_prev and prev_target is not None:
            for seg in prior_segments:
                if seg.segment_index <= prev_target.segment_index:
                    continue
                if seg.segment_index == closing_index:
                    items = closing_items
                else:
                    items = read_segment_raw_items(seg)
                handoff_sources.append(
                    HandoffSourceSegment(seg.segment_index, seg.runtime, seg.runtime_label, seg.transcript_path, items)
                )
            handoff_mode: HandoffMode = "delta"
        else:
            for seg in prior_segments:
                if seg.segment_index == closing_index:
                    continue
                items = read_segment_raw_items(seg)
                handoff_sources.append(
                    HandoffSourceSegment(seg.segment_index, seg.runtime, seg.runtime_label, seg.transcript_path, items)
                )
            handoff_sources.append(
                HandoffSourceSegment(
                    closing_index, current_rt.name, current_rt.config.display_label, closing_path, closing_items
                )
            )
            handoff_mode = "full"

        has_context = count_real_turns(handoff_sources) > 0
        if not has_context:
            handoff_mode = "none"

        now = datetime.now(UTC)
        closing_launch_args = user_launch_options(list(record.launch_args or []), current_rt.config)

        if record.sleeping:
            handoff_status: HandoffStatus = "pending_wake" if has_context else "synced"
            new_seg = self.segments.close_and_open(
                session_id=record.id,
                closing_runtime=current_rt.name,
                closing_runtime_label=current_rt.config.display_label,
                closing_agent_id=closing_agent_id,
                closing_transcript_path=closing_path,
                closing_transcript_key=current_rt.config.transcript,
                closing_launch_args=closing_launch_args,
                closing_account=record.account,
                closing_end_seq=closing_end_seq,
                closing_started_at=record.created_at,
                opening_runtime=target_rt.name,
                opening_runtime_label=target_rt.config.display_label,
                opening_agent_id=resume_agent_id,
                opening_transcript_path=opening_transcript_path,
                opening_transcript_key=target_rt.config.transcript,
                opening_launch_args=new_options,
                opening_account=target_account,
                opening_start_seq=opening_start_seq,
                handoff_mode=handoff_mode,
                handoff_status=handoff_status,
                handoff_summary=self._initial_summary(handoff_mode, current_rt, target_rt, has_context),
                switched_at=now,
            )
            updated_record = dataclasses.replace(
                record,
                runtime=target_rt.name,
                agent_id=resume_agent_id,
                launch_args=new_options,
                account=target_account,
                launch_home=None,
            )
            local.repo.upsert(updated_record)
            local.options_at[record.id] = now
            self._notify_switch(record.id, new_seg)
            return self.directory.get(record.id)

        # Live switch: close outgoing pane and launch target runtime in place under the same session ID.
        again = dataclasses.replace(
            record,
            runtime=target_rt.name,
            agent_id=resume_agent_id,
            launch_args=new_options,
            account=target_account,
            launch_home=None,
            interrupted_at=now,
            sleeping=False,
        )
        fallback = dataclasses.replace(
            record,
            agent_id=closing_agent_id,
            interrupted_at=now,
            sleeping=False,
        )

        closing = local._closing(record)
        local.tmux.kill_session(record.pane.socket, record.tmux_session)
        if closing is not None and local.stopping is not None:
            local.stopping.after_close(closing)

        try:
            local.launch(
                target_rt,
                record.cwd,
                full_args,
                None,
                hooks=True,
                again=again,
                saved_account=target_account,
                preserve_args=True,
            )
        except Exception:
            local.repo.upsert(fallback)
            local.live.pop(record.id, None)
            raise

        if self.directory.transcripts is not None:
            self.directory.transcripts.forget(record.id)

        handoff_status = "syncing" if has_context else "synced"
        new_seg = self.segments.close_and_open(
            session_id=record.id,
            closing_runtime=current_rt.name,
            closing_runtime_label=current_rt.config.display_label,
            closing_agent_id=closing_agent_id,
            closing_transcript_path=closing_path,
            closing_transcript_key=current_rt.config.transcript,
            closing_launch_args=closing_launch_args,
            closing_account=record.account,
            closing_end_seq=closing_end_seq,
            closing_started_at=record.created_at,
            opening_runtime=target_rt.name,
            opening_runtime_label=target_rt.config.display_label,
            opening_agent_id=resume_agent_id,
            opening_transcript_path=opening_transcript_path,
            opening_transcript_key=target_rt.config.transcript,
            opening_launch_args=new_options,
            opening_account=target_account,
            opening_start_seq=opening_start_seq,
            handoff_mode=handoff_mode,
            handoff_status=handoff_status,
            handoff_summary=self._initial_summary(handoff_mode, current_rt, target_rt, has_context),
            switched_at=now,
        )
        self._notify_switch(record.id, new_seg)

        if has_context:
            self._schedule_handoff(
                session_id=record.id,
                session_name=record.name,
                cwd=record.cwd,
                segment=new_seg,
                from_rt=current_rt,
                to_rt=target_rt,
                mode=handoff_mode,
                sources=handoff_sources,
            )

        logger.info(
            "switched session %s from %s to %s (mode=%s resumed=%s)",
            record.id,
            current_rt.name,
            target_rt.name,
            handoff_mode,
            bool(resume_agent_id),
        )
        return self.directory.get(record.id)

    def deliver_pending_wake_handoff(self, session_id: str) -> None:
        """Called right after a sleeping session wakes if it switched runtimes while sleeping."""
        if self.segments is None:
            return
        active = self.segments.active(session_id)
        if active is None or active.handoff_status != "pending_wake":
            return
        local = self.directory.local
        record = local.repo.get(session_id)
        if record is None or record.interrupted_at is not None:
            return
        to_rt = local.runtime_of(record)
        if to_rt is None:
            return
        from_rt = local.runtimes.get(active.from_runtime or "") or to_rt
        all_segments = self.segments.list(session_id)
        prev_target = self.segments.latest_for_runtime(session_id, to_rt.name)
        sources: list[HandoffSourceSegment] = []
        mode: HandoffMode = active.handoff_mode or "full"
        for seg in all_segments:
            if seg.segment_index >= active.segment_index:
                continue
            if mode == "delta" and prev_target is not None and seg.segment_index <= prev_target.segment_index:
                continue
            sources.append(
                HandoffSourceSegment(
                    seg.segment_index, seg.runtime, seg.runtime_label, seg.transcript_path, read_segment_raw_items(seg)
                )
            )
        if count_real_turns(sources) == 0:
            self.segments.update_handoff(session_id, active.segment_index, status="synced", mode="none")
            self._notify_switch(session_id, self.segments.active(session_id))
            return
        self.segments.update_handoff(session_id, active.segment_index, status="syncing")
        self._deliver_handoff(
            session_id=session_id,
            session_name=record.name,
            cwd=record.cwd,
            segment=active,
            from_rt=from_rt,
            to_rt=to_rt,
            mode=mode,
            sources=sources,
        )

    @staticmethod
    def _initial_summary(mode: HandoffMode, from_rt: Runtime, to_rt: Runtime, has_context: bool) -> str:
        if not has_context:
            return (
                f"Switched from {from_rt.config.display_label} to {to_rt.config.display_label} (no prior turns to sync)"
            )
        if mode == "delta":
            return (
                f"Resuming {to_rt.config.display_label} thread and syncing new turns "
                f"from {from_rt.config.display_label}…"
            )
        return f"Syncing conversation context from {from_rt.config.display_label} to {to_rt.config.display_label}…"

    def _notify_switch(self, session_id: str, seg: SessionSegment | None) -> None:
        self.publish("sessions", None)
        if seg is not None and seg.segment_index > 0:
            self.publish(
                f"conversation:{session_id}",
                ConversationNews([switch_divider_item(seg)], stitched_thread(session_id)),
            )

    def _schedule_handoff(
        self,
        *,
        session_id: str,
        session_name: str,
        cwd: str,
        segment: SessionSegment,
        from_rt: Runtime,
        to_rt: Runtime,
        mode: HandoffMode,
        sources: list[HandoffSourceSegment],
    ) -> None:
        thread = threading.Thread(
            target=self._deliver_handoff,
            kwargs={
                "session_id": session_id,
                "session_name": session_name,
                "cwd": cwd,
                "segment": segment,
                "from_rt": from_rt,
                "to_rt": to_rt,
                "mode": mode,
                "sources": sources,
            },
            name=f"handoff-{session_id[:8]}-{segment.segment_index}",
            daemon=True,
        )
        thread.start()

    def _is_still_active_segment(self, session_id: str, segment_index: int) -> bool:
        if self.segments is None:
            return False
        cur = self.segments.active(session_id)
        if cur is None or cur.segment_index != segment_index:
            return False
        record = self.directory.local.repo.get(session_id)
        return record is not None and record.interrupted_at is None

    def _pane_ready(self, session_id: str, runtime: Runtime) -> bool:
        local = self.directory.local
        record = local.repo.get(session_id)
        if record is None or record.interrupted_at is not None:
            return False
        live = local.live_of(session_id)
        if live.linked and runtime.config.server:
            return local._merge(record, live).state == AgentState.IDLE
        try:
            raw = local.tmux.capture(record.pane, history=0)
        except Exception:  # noqa: BLE001
            return False
        if raw is None:
            return False
        plain = ANSI.sub("", raw)
        cls = runtime.classify(plain)
        return cls.state == AgentState.IDLE and not cls.box_missing

    def _wait_ready(self, session_id: str, runtime: Runtime, segment_index: int, timeout: float) -> bool:
        deadline = time.monotonic() + timeout
        while not self._stop.is_set() and time.monotonic() < deadline:
            if not self._is_still_active_segment(session_id, segment_index):
                return False
            if self._pane_ready(session_id, runtime):
                return True
            self._stop.wait(self.poll_seconds)
        return False

    def _wait_ack_done(self, session_id: str, runtime: Runtime, segment_index: int, timeout: float) -> None:
        """Waits briefly for the agent to finish its short handoff acknowledgement turn."""
        deadline = time.monotonic() + timeout
        saw_busy = False
        start = time.monotonic()
        while not self._stop.is_set() and time.monotonic() < deadline:
            if not self._is_still_active_segment(session_id, segment_index):
                return
            local = self.directory.local
            record = local.repo.get(session_id)
            if record is None:
                return
            state = local.effective(record).state
            if state == AgentState.BUSY:
                saw_busy = True
            elif saw_busy and state == AgentState.IDLE:
                return
            elif not saw_busy and time.monotonic() - start >= min(2.0, timeout):
                # Some fake/fast backends return directly to idle without a visible busy frame.
                if self._pane_ready(session_id, runtime):
                    return
            self._stop.wait(self.poll_seconds)

    def _deliver_handoff(
        self,
        *,
        session_id: str,
        session_name: str,
        cwd: str,
        segment: SessionSegment,
        from_rt: Runtime,
        to_rt: Runtime,
        mode: HandoffMode,
        sources: list[HandoffSourceSegment],
    ) -> None:
        assert self.segments is not None
        try:
            active_summarizer = self.summarizer() if self.summarizer else None
            pkg = build_handoff_package(
                session_id=session_id,
                session_name=session_name,
                cwd=cwd,
                segment_index=segment.segment_index,
                from_runtime=from_rt.name,
                from_label=from_rt.config.display_label,
                to_runtime=to_rt.name,
                to_label=to_rt.config.display_label,
                mode=mode,
                segments=sources,
                handoff_dir=self.handoff_dir,
                summarizer=active_summarizer,
            )
            if not self._is_still_active_segment(session_id, segment.segment_index):
                return
            self.segments.update_handoff(
                session_id,
                segment.segment_index,
                status="syncing",
                summary=pkg.summary,
                handoff_file=pkg.handoff_file,
                prompt_id=pkg.prompt_id,
                mode=pkg.mode,
            )
            self._notify_switch(session_id, self.segments.active(session_id))

            if not self._wait_ready(session_id, to_rt, segment.segment_index, self.ready_seconds):
                if not self._is_still_active_segment(session_id, segment.segment_index):
                    return
                self.segments.update_handoff(
                    session_id,
                    segment.segment_index,
                    status="failed",
                    error=f"{to_rt.config.display_label} did not reach an idle prompt in time to receive context",
                )
                self._notify_switch(session_id, self.segments.active(session_id))
                return

            self.send_input(session_id, SendInput(text=pkg.message, enter=True))
            self._wait_ack_done(session_id, to_rt, segment.segment_index, self.ack_seconds)
            if not self._is_still_active_segment(session_id, segment.segment_index):
                return
            self.segments.update_handoff(
                session_id,
                segment.segment_index,
                status="synced",
                summary=pkg.summary,
                handoff_file=pkg.handoff_file,
                prompt_id=pkg.prompt_id,
                mode=pkg.mode,
            )
            self._notify_switch(session_id, self.segments.active(session_id))
        except Exception as exc:  # noqa: BLE001
            logger.exception("session %s: cross-agent handoff failed", session_id)
            if self._is_still_active_segment(session_id, segment.segment_index):
                self.segments.update_handoff(
                    session_id,
                    segment.segment_index,
                    status="failed",
                    error=str(exc),
                )
                self._notify_switch(session_id, self.segments.active(session_id))
