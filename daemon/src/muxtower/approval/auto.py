"""Per-session auto-approve. Acts only on states the runtime marks safe, only when the dialog is
recognised on the live screen (strict), and never for a session the owner has not opted in."""

import asyncio
import logging
import time
from dataclasses import dataclass
from typing import Any

from muxtower.approval.service import ApprovalService
from muxtower.errors import Conflict
from muxtower.infra.audit import AuditLog
from muxtower.infra.bus import EventBus

logger = logging.getLogger("muxtower.auto_approve")
RETRY_SECONDS = 0.5
RETRY_FOR_SECONDS = 6.0
VERIFY_SECONDS = 1.0  # re-check after sending keys so a swallowed keypress (e.g. TUI mount guard) is retried
SWEEP_SECONDS = 2.0  # periodic safety-net sweep for prompts surviving a restart or missed transitions
MAX_APPROVE_ATTEMPTS = 4  # cap consecutive sends against the exact same unchanged dialog screen


@dataclass
class _Attempt:
    screen: str
    count: int
    at: float  # monotonic
    exhausted: bool = False


class AutoApprover:
    def __init__(self, approvals: ApprovalService, audit: AuditLog) -> None:
        self.approvals = approvals
        self.audit = audit
        self._attempts: dict[str, _Attempt] = {}

    def _eligible(self, session_id: str) -> bool:
        sessions = self.approvals.sessions
        record = sessions.repo.get(session_id)
        if record is None or record.interrupted_at or not record.auto_approve or sessions.live_of(session_id).shared:
            return False
        runtime = sessions.runtime_of(record)
        state = sessions.effective(record).state
        return runtime is not None and state in runtime.config.auto_approve_states

    def _attempt_approve(self, session_id: str) -> tuple[str, str | None, float]:
        """Verify eligibility, snapshot the live screen, and approve strictly in one worker-thread call."""
        if not self._eligible(session_id):
            return ("done", None, 0.0)
        sessions = self.approvals.sessions
        record = sessions.repo.get(session_id)
        if record is None or record.interrupted_at or not record.auto_approve or sessions.live_of(session_id).shared:
            return ("done", None, 0.0)
        screen_text = sessions.tmux.capture(record.pane)
        sent_at = time.monotonic()
        try:
            result = self.approvals.approve(session_id, None, True)
        except Conflict as exc:
            if "no approving choice" in str(exc) and screen_text is not None:
                return ("no_choice", screen_text, sent_at)
            return ("retry", None, sent_at)
        self.audit.record("auto-approve", "approve", session_id, f"state={result.state}")
        return ("approved", screen_text, sent_at)

    def _live_pending_screen(self, session_id: str, *, since: float) -> str | None:
        """Return the live screen text if the session is still showing an auto-approvable dialog after `since`."""
        sessions = self.approvals.sessions
        record = sessions.repo.get(session_id)
        if record is None or record.interrupted_at or not record.auto_approve or sessions.live_of(session_id).shared:
            return None
        runtime = sessions.runtime_of(record)
        if runtime is None or not runtime.config.auto_approve_states:
            return None
        live = sessions.live_of(record.id)
        if live.hook is not None and live.hook.at > since and live.hook.state not in runtime.config.auto_approve_states:
            return None
        text = sessions.tmux.capture(record.pane)
        if text is None:
            return None
        if runtime.classify(text).state not in runtime.config.auto_approve_states:
            return None
        return text

    def _sweep_candidates(self, active: set[str]) -> list[str]:
        """Eligible auto-approve sessions that are not already being driven or exhausted on an unchanged screen."""
        sessions = self.approvals.sessions
        eligible: list[str] = []
        live_ids: set[str] = set()
        for record in sessions.repo.list():
            live_ids.add(record.id)
            if record.id in active or record.interrupted_at or not record.auto_approve:
                continue
            if not self._eligible(record.id):
                self._attempts.pop(record.id, None)
                continue
            prev = self._attempts.get(record.id)
            if prev is not None and prev.exhausted:
                current = sessions.tmux.capture(record.pane)
                if current is None or current == prev.screen:
                    continue
                self._attempts.pop(record.id, None)
            eligible.append(record.id)
        for sid in list(self._attempts):
            if sid not in live_ids and sid not in active:
                self._attempts.pop(sid, None)
        return eligible

    async def _try_once(self, session_id: str) -> tuple[str, str | None, float]:
        for _ in range(int(RETRY_FOR_SECONDS / RETRY_SECONDS)):
            outcome, screen_text, sent_at = await asyncio.to_thread(self._attempt_approve, session_id)
            if outcome != "retry":
                return (outcome, screen_text, sent_at)
            await asyncio.sleep(RETRY_SECONDS)  # dialog not drawn yet
        return ("retry", None, 0.0)

    async def _try(self, session_id: str) -> None:
        await self._try_once(session_id)

    async def _drive(self, session_id: str) -> None:
        """Approve `session_id` and verify the dialog actually clears, retrying swallowed keypresses and
        back-to-back dialogs up to MAX_APPROVE_ATTEMPTS per unchanged screen."""
        while True:
            outcome, screen_text, sent_at = await self._try_once(session_id)
            if outcome == "done":
                self._attempts.pop(session_id, None)
                return
            if outcome == "no_choice":
                if screen_text is not None:
                    self._attempts[session_id] = _Attempt(screen_text, MAX_APPROVE_ATTEMPTS, sent_at, exhausted=True)
                return
            if outcome != "approved":
                self._attempts.pop(session_id, None)
                return

            prev = self._attempts.get(session_id)
            count = prev.count + 1 if prev is not None and prev.screen == (screen_text or "") else 1
            self._attempts[session_id] = _Attempt(screen_text or "", count, sent_at)

            await asyncio.sleep(VERIFY_SECONDS * count)
            remaining = await asyncio.to_thread(self._live_pending_screen, session_id, since=sent_at)
            if remaining is None:
                self._attempts.pop(session_id, None)
                return
            if remaining != (screen_text or ""):
                # Screen changed to a new dialog (e.g. back-to-back tool permission): start fresh.
                self._attempts.pop(session_id, None)
                continue
            if count >= MAX_APPROVE_ATTEMPTS:
                logger.warning("auto-approve gave up after %d attempts on unchanged dialog for %s", count, session_id)
                self._attempts[session_id] = _Attempt(remaining, count, time.monotonic(), exhausted=True)
                return

    async def _run_session(self, session_id: str) -> None:
        try:
            await self._drive(session_id)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("auto-approve failed for %s", session_id)

    async def run_loop(self, bus: EventBus) -> None:
        queue: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()
        bus.subscribe("attention:*", queue)
        bus.subscribe("auto_approve:*", queue)
        tasks: dict[str, asyncio.Task[None]] = {}

        def spawn(session_id: str, *, reset: bool = False) -> None:
            if reset:
                self._attempts.pop(session_id, None)
            existing = tasks.get(session_id)
            if existing is not None and not existing.done():
                return
            task = asyncio.create_task(self._run_session(session_id))
            tasks[session_id] = task

            def _cleanup(done: asyncio.Task[None]) -> None:
                if tasks.get(session_id) is done:
                    tasks.pop(session_id, None)

            task.add_done_callback(_cleanup)

        try:
            while True:
                try:
                    topic, _ = await asyncio.wait_for(queue.get(), timeout=SWEEP_SECONDS)
                except TimeoutError:
                    for sid in await asyncio.to_thread(self._sweep_candidates, set(tasks)):
                        spawn(sid)
                    continue
                session_id = topic.split(":", 1)[1]
                spawn(session_id, reset=topic.startswith("auto_approve:"))
        finally:
            for task in list(tasks.values()):
                task.cancel()
            if tasks:
                await asyncio.gather(*tasks.values(), return_exceptions=True)
