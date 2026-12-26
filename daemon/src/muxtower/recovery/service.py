"""Starting again the sessions whose machine restarted under them (`sessions/interrupted.py` tells them
apart and keeps them). Each is started in its folder with the options it was started with, resuming its
conversation, under its own id: its name, marks, role, project and tasks stay with it. Nothing is sent to
it, so it does not carry on working by itself.

`recovery.mode`: ask (the app lists them, all ticked, and the owner starts again those they keep ticked;
a push says so), auto (started again as soon as they are found), off (let go, as before). A node keeps
and starts its own: the hub asks it over the link (`recover`).

An archived session is started again the same way (`resume`): on the machine it ran on, in its folder (or
another the owner gives when it is gone), its conversation resumed (Claude Code's by where it went on last,
`continued-in`), under its own id, so its name, role, project, pins and notifications are its own again;
it leaves Archived. `resumable` says when it cannot, and why.

**A start that fails puts it back.** Its agent may end at once (a conversation it no longer has, a bad option):
its pane gone before it has run `PROVEN_SECONDS`, the session is not forgotten (as one ended is) but put back
where it was, Archived with its kept copy, or interrupted (`ended_early`, asked by `reconcile.py`). The hold is
a row in `resuming` (the archived row moved there as it starts, in one transaction), so a daemon restart loses
nothing: a pane gone while its row is there is put back, however long the daemon was away. `check` deletes the
row once the session has run that long and its pane is there when asked, and puts back one whose live record
went without being asked (`settle`)."""

import asyncio
import logging
import os
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from muxtower.agents.account_models import AccountBinding
from muxtower.config import RecoverySettings
from muxtower.errors import BoxTaken, Conflict, Invalid, NotFound, Unavailable
from muxtower.infra.bus import EventBus
from muxtower.recovery.resumable import Resumability, relaunch_of
from muxtower.runtimes.models import AgentState
from muxtower.sessions.archive import SessionArchive
from muxtower.sessions.interrupted import resume_args
from muxtower.sessions.models import ResumeBlock, Session
from muxtower.sessions.ports import ArchiveRecord, ConversationLookup, SessionRecord, SessionSource
from muxtower.sessions.service import SessionService
from muxtower.teams.heads import events_head
from muxtower.terminal.models import SendInput
from muxtower.terminal.ports import PaneRef

logger = logging.getLogger("muxtower.recovery")

CHECK_SECONDS = 30.0  # besides every change of the session list
PROVEN_SECONDS = 60.0  # a session started again whose pane lasts this long has started: no longer put back
_AUTO_CONTINUE_BODY = (
    "Your session was interrupted by a restart and automatically resumed. "
    "Please check your previous progress and continue any interrupted work or background/cron tasks."
)
AUTO_CONTINUE_PROMPT = f"{events_head()} {_AUTO_CONTINUE_BODY}"
AUTO_CONTINUE_TIMEOUT_SECONDS = 120.0  # give up if a recovered agent stays blocked (e.g. login) this long
AUTO_CONTINUE_NO_PROMPT_DELAY = 2.0  # brief settle wait for resumable runtimes without a prompt-box regex


def _local_id(session_id: str) -> str:
    return session_id.rsplit("~", 1)[-1]  # a node's session as the hub lists it: <node>~<its id there>


class RecoveryService:
    def __init__(
        self, sessions: SessionService, settings: RecoverySettings,
        on_node: Callable[[str], bool] = lambda _: False, ask_node: Callable[[str], Session] | None = None,
        archive: SessionArchive | None = None, processes: ConversationLookup | None = None,
    ) -> None:  # fmt: skip
        self.sessions = sessions
        self.settings = settings
        self.on_node = on_node  # a node's session, as the hub lists it
        self.ask_node = ask_node  # starts one again on its node
        self.archive = archive
        self.processes = processes  # finds a conversation's transcript, and where it went on
        # The hub's: whether a node is online, and asking one to start an archived session again.
        self.node_online: Callable[[str], bool] = lambda _: False
        self.ask_node_resume: Callable[[str, str, str | None], Session] | None = None
        self._launch_lock = threading.Lock()
        self._told: set[str] = set()  # interrupted sessions already handled for `mode`
        self.now: Callable[[], datetime] = lambda: datetime.now(UTC)
        self.clock: Callable[[], float] = time.monotonic
        # Wired by app.py: sends the continuation prompt once a recovered busy session's prompt is ready.
        self.send_input: Callable[[str, SendInput], None] | None = None
        self.input_lock: Callable[[str], threading.Lock] | None = None
        self._continue_since: dict[str, float] = {}
        self._continue_lock = threading.Lock()
        self._holding = threading.Lock()  # one decision per hold at a time (reconcile, check, archiving)
        if sessions is not None:  # (a hub-only test builds one without)
            sessions.ended_early = self.ended_early
        self.resumability = Resumability(sessions, processes, lambda node: self.node_online(node))
        if archive is not None:
            archive.judge = self.resumability.resumable_all
            archive.on_kept = self.proven

    def interrupted(self) -> list[Session]:
        """The sessions here that wait to be started again."""
        return [self.sessions.view(r) for r in self.sessions.repo.list() if r.interrupted_at and not r.sleeping]

    def recover(self, session_ids: list[str]) -> list[Session]:
        """Starts each again, or raises the first failure after processing the whole batch."""
        started, failures = self.recover_many(session_ids)
        if failures:
            raise failures[0][1]
        return started

    def recover_many(
        self, session_ids: list[str], *, auto_continue: bool = False
    ) -> tuple[list[Session], list[tuple[str, Exception]]]:
        started: list[Session] = []
        failures: list[tuple[str, Exception]] = []
        for session_id in dict.fromkeys(session_ids):
            try:
                with self._launch_lock:
                    session = self._recover(session_id, auto_continue=auto_continue)
                if session is not None:
                    started.append(session)
            except (Conflict, Invalid, NotFound, Unavailable) as exc:
                failures.append((session_id, exc))
        return started, failures

    def _recover(self, session_id: str, *, auto_continue: bool = False) -> Session | None:
        if self.on_node(session_id):
            if self.ask_node is None:
                raise Conflict(f"{session_id} runs on a node, which this daemon cannot ask")
            return self.ask_node(session_id)
        record = self.sessions.repo.get(session_id)
        if record is None:
            raise NotFound(f"unknown session {session_id}")
        if record.interrupted_at is None:
            return None
        runtime = self.sessions.runtime_of(record)
        if runtime is None:
            raise Conflict(f"{record.runtime} is no longer a runtime here")
        runtime = self.sessions.concierge_runtime(runtime, self.sessions.is_concierge(record.id))
        if record.agent_id:
            record.agent_id = self.resumability.main_agent(record.runtime, record.agent_id, record.account)
        should_continue = bool(auto_continue and record.interrupted_busy and runtime.config.resume and record.agent_id)
        args = resume_args(record, runtime.config, wake=record.sleeping)
        logger.info("starting interrupted session %s (%s) again", record.id, record.name)
        started = self.sessions.launch(
            runtime,
            record.cwd,
            args,
            None,
            hooks=True,
            again=record,
            keep_interrupted_busy=should_continue,
            preserve_args=record.sleeping,
        )
        if should_continue:
            with self._continue_lock:
                self._continue_since[record.id] = self.clock()
        if self.archive is not None:
            self.archive.repo.hold(record.id, self.now())
        return started

    # --- archived sessions ---------------------------------------------------------------------

    def resumable(self, record: ArchiveRecord, view: Session) -> ResumeBlock | None:
        """None when it can be started again; else why not (`ResumeBlock`, `resumable.py`)."""
        return self.resumability.resumable(record, view)

    def resume(self, session_id: str, cwd: str | None = None) -> Session:
        """Blocking. Starts an archived session again (here, or on its node), its conversation resumed, under
        its own id; it leaves Archived. `cwd`: another folder, when its own is gone. Conflict says why not."""
        with self._launch_lock:
            return self._resume(session_id, cwd)

    def _resume(self, session_id: str, cwd: str | None) -> Session:
        if self.archive is None or (record := self.archive.record(session_id)) is None:
            raise NotFound(f"{session_id} is not archived")
        view = Session.model_validate_json(record.session)
        node = view.node
        if node is None and self.on_node(session_id) and (found := self.archive.get(session_id)):
            node = found.node
        if node:
            if self.ask_node_resume is None:
                raise Conflict(f"{session_id} ran on {node}, which this daemon cannot ask")
            if not self.node_online(node):
                raise Conflict(f"{node} is offline: it can be started again once it is back")
            started = self.ask_node_resume(node, _local_id(session_id), cwd)
            self.archive.delete(session_id)
            return started
        blocked = self.resumable(record, view)
        if cwd is not None:
            cwd = os.path.abspath(os.path.expanduser(cwd))
            if not os.path.isdir(cwd):
                raise Invalid(f"not a directory: {cwd}")
            if blocked and blocked.code == "folder":
                blocked = None
        if blocked:
            raise Conflict(blocked.reason)
        runtime = self.sessions.resolve_runtime(view.runtime)
        kept = relaunch_of(record)
        named_at = kept.get("named_at")
        again = SessionRecord(
            id=view.id, name=view.name, runtime=runtime.name, cwd=cwd or view.cwd or "", source=SessionSource.LAUNCHED,
            pane=PaneRef("", ""), tmux_session="", hook_token_hash=None,
            auto_approve=bool(kept.get("auto_approve")),
            created_at=datetime.fromisoformat(kept["created_at"]) if kept.get("created_at") else view.created_at,
            named=bool(kept.get("named", True)), named_at=datetime.fromisoformat(named_at) if named_at else None,
            account=AccountBinding.model_validate(kept["account"]) if kept.get("account") else None,
            launch_home=kept.get("launch_home"),
            launch_args=kept.get("launch_args"), agent_id=self.resumability.agent_of(record, view),
            fork_of=kept.get("fork_of") or view.fork_of, fork_source_id=kept.get("fork_source_id"),
        )  # fmt: skip
        runtime = self.sessions.concierge_runtime(runtime, self.sessions.is_concierge(again.id))
        if again.agent_id:
            again.agent_id = self.resumability.main_agent(again.runtime, again.agent_id, again.account)
        args = resume_args(again, runtime.config)
        logger.info("starting archived session %s (%s) again", again.id, again.name)
        started = self.sessions.launch(runtime, again.cwd, args, None, hooks=True, again=again)
        self.archive.take_out(session_id, self.now())
        return started

    def proven(self, session_id: str) -> None:
        """No longer a start to put back (archived again, by the owner)."""
        if self.archive is not None:
            with self._holding:
                self.archive.repo.release(session_id)

    def settle(self) -> None:
        """Blocking. Each hold decided where nothing else asks: proven once it has run `PROVEN_SECONDS` with its pane
        there when asked (not just its record kept), put back when its live record went without being asked (an
        interrupted one waits: its next start decides)."""
        if self.archive is None:
            return
        now = self.now()
        with self._holding:
            for session_id, (archived, started_at) in self.archive.repo.holds().items():
                record = self.sessions.repo.get(session_id)
                if record is None:
                    if archived is not None and self.archive.put_back(archived):
                        logger.warning("session %s: its start did not last; back under Archived", session_id)
                    self.archive.repo.release(session_id)
                elif (
                    not record.interrupted_at
                    and (now - started_at).total_seconds() >= PROVEN_SECONDS
                    and self.sessions.tmux.launch_marks(record.pane) is not None  # its pane there now, asked
                ):
                    self.archive.repo.release(session_id)

    def ended_early(self, record: SessionRecord) -> bool:
        """Its pane is gone: when it was started again moments ago, put back where it was (Archived, with its
        kept copy, or interrupted) instead of forgotten; whether it was. Never over what happened since (from a
        reconcile's older look): archived again, or already let go."""
        if self.archive is None:
            return False
        with self._holding:
            held = self.archive.repo.holds().get(record.id)
            if held is None:
                return False
            self.archive.repo.release(record.id)
            if self.archive.record(record.id) is not None or self.sessions.repo.get(record.id) is None:
                return False
        archived, _ = held
        if archived is not None:
            if self.archive.put_back(archived):  # before its live record goes: what is counted for it stays
                logger.warning("session %s (%s): resume failed: its agent exited at once; back under Archived",
                               record.id, record.name)  # fmt: skip
            self.sessions.forget(record.id)
        else:
            logger.warning("session %s (%s): starting it again failed: its agent exited at once; interrupted again",
                           record.id, record.name)  # fmt: skip
            self.sessions.interrupt(record)
            self._told.add(record.id)  # handled: not started again by itself (auto) in a loop
            if self.archive.record(record.id) is not None:  # archived meanwhile (after the look above): that wins
                self.sessions.forget(record.id)
        return True

    def deliver_continues(self) -> None:
        """Called after each monitor tick: sends a continuation prompt once an auto-recovered busy session is
        idle at its prompt box. Idle-before-interruption sessions are never queued here."""
        if self.send_input is None or self.sessions is None:
            return
        pending = [r for r in self.sessions.repo.list() if r.interrupted_busy and not r.interrupted_at]
        active_ids = {r.id for r in pending}
        with self._continue_lock:
            for stale in set(self._continue_since) - active_ids:
                del self._continue_since[stale]
        now = self.clock()
        for record in pending:
            with self._continue_lock:
                since = self._continue_since.setdefault(record.id, now)
            runtime = self.sessions.runtime_of(record)
            if runtime is None or not runtime.config.resume or not record.agent_id:
                self._clear_continue(record.id)
                continue
            if now - since > AUTO_CONTINUE_TIMEOUT_SECONDS:
                logger.warning(
                    "session %s (%s): gave up waiting to auto-continue after recovery", record.id, record.name
                )
                self._clear_continue(record.id)
                continue
            live = self.sessions.live.get(record.id)
            if live is None or live.screen is None:
                continue
            eff = self.sessions.effective(record)
            if eff.state == AgentState.BUSY:
                self._clear_continue(record.id)  # already resumed working on its own or via owner input
                continue
            if eff.state != AgentState.IDLE:
                continue  # wait for trust/permission/login dialog to clear
            if runtime.prompt is not None:
                if live.screen.classification.box_missing:
                    continue  # CLI is still booting; prompt box not rendered yet
            elif now - since < AUTO_CONTINUE_NO_PROMPT_DELAY:
                continue
            lock = self.input_lock(record.id) if self.input_lock else None
            if lock is not None and not lock.acquire(blocking=False):
                continue
            try:
                fresh = self.sessions.repo.get(record.id)
                if fresh is None or fresh.interrupted_at or not fresh.interrupted_busy:
                    self._clear_continue(record.id)
                    continue
                self._clear_continue(record.id)
                logger.info("session %s (%s): sending auto-continue prompt after recovery", record.id, record.name)
                self.send_input(record.id, SendInput(text=f"{events_head()} {_AUTO_CONTINUE_BODY}", enter=True))
            except BoxTaken:
                logger.info("session %s (%s): input box holds text; skipping auto-continue", record.id, record.name)
            except Exception:  # noqa: BLE001 - never let a failed auto-continue break the monitor loop
                logger.warning("session %s (%s): could not send auto-continue prompt", record.id, record.name)
            finally:
                if lock is not None:
                    lock.release()

    def _clear_continue(self, session_id: str) -> None:
        self.sessions.repo.set_interrupted_busy(session_id, False)
        with self._continue_lock:
            self._continue_since.pop(session_id, None)

    def check(self) -> int:
        """Blocking. Handles the newly interrupted by `mode`; returns how many the owner is to be asked about."""
        self.settle()
        records = {r.id: r for r in self.sessions.repo.list() if r.interrupted_at and not r.sleeping}
        found = set(records)
        # Recover sessions that were busy first, then most recently active first (never alphabetical by hex id).
        new = sorted(
            found - self._told,
            key=lambda sid: (
                not records[sid].interrupted_busy,
                -(records[sid].last_active_at or records[sid].interrupted_at or records[sid].created_at).timestamp(),
                sid,
            ),
        )
        self._told &= found
        if not new:
            return 0
        self._told |= set(new)
        if self.settings.mode == "auto":
            _, failures = self.recover_many(new, auto_continue=True)
            for session_id, error in failures:
                logger.warning("could not automatically recover session %s: %s", session_id, error)
            return len(failures)
        if self.settings.mode == "off":
            for session_id in new:
                self.sessions.forget(session_id)
            return 0
        return len(new)

    async def run_loop(self, bus: EventBus) -> None:
        queue: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()
        bus.subscribe("sessions", queue)
        while True:
            try:
                asked = await asyncio.to_thread(self.check)
                if asked:
                    bus.publish("recovery:interrupted", asked)
                    bus.publish("sessions", None)
            except Exception:
                logger.exception("could not look at interrupted sessions")
            try:
                await asyncio.wait_for(queue.get(), CHECK_SECONDS)
            except TimeoutError:
                pass
