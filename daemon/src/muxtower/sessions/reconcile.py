"""The registry made to match tmux, every tick: a session whose pane is gone is forgotten (it ended) or kept
as interrupted (its tmux server restarted under it: `interrupted.py`), and an agent found running in a
pane nobody owns is adopted. Mixed into `Monitor`, which holds what it keeps between ticks.

A pane muxtower started always has its session: one not listed is asked for directly before its session is
let go (a listing can miss a pane that still runs), and a pane of muxtower's own (`mxt-…`, its id and hook
token in its tmux session's environment) whose session is missing, or kept as interrupted, gets it back
(`_restore`), under its own id, with its hooks wired again. Known by those marks, never by the command it
runs: on macOS, Claude Code's is its version."""

import hashlib
import logging
import os
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Literal

from muxtower.agents.account_launch import ACCOUNT_MARK
from muxtower.agents.account_models import AccountBinding
from muxtower.hooks.ports import HOOK_TOKEN_ENV, MCP_TOKEN_ENV
from muxtower.sessions.exits import launched, settle_exit
from muxtower.sessions.launch_marks import LAUNCHED_PREFIX, ours, runtime_started
from muxtower.sessions.ports import SessionRecord, SessionSource
from muxtower.sessions.service import SessionService
from muxtower.terminal.ports import PaneInfo, PaneRef

logger = logging.getLogger("muxtower.monitor")

ASK_AGAIN_SECONDS = 600.0  # an mxt- pane found not to carry a session of ours is asked again after this


def display_name(pane: PaneInfo) -> str:
    """tmux names unnamed sessions 0, 1, 2…; the working directory says more than that."""
    if pane.session_name.isdigit():
        return os.path.basename(pane.cwd.rstrip("/")) or pane.cwd or f"tmux {pane.session_name}"
    return pane.session_name


class Reconciler:
    service: SessionService
    _panes: dict[tuple[str, str], PaneInfo]
    _captured: dict[str, tuple[float, float]]
    _seen_servers: dict[str, str]
    _skipped: dict[tuple[str, str, int, str, str], float]  # mxt- panes left alone: when
    input_lock: Callable[[str], threading.Lock]
    _deferred: set[str]
    _protected: set[tuple[str, str, int]]  # launched panes with `remain-on-exit failed` set this run

    def _adopted_record(self, pane: PaneInfo, runtime: str) -> SessionRecord:
        # Keyed by pane, not session name: renaming the tmux session must not make it a new session.
        digest = hashlib.sha256(f"{pane.socket}:{pane.pane_id}:{pane.pid}".encode()).hexdigest()
        return SessionRecord(
            id="a" + digest[:11],
            name=display_name(pane),
            runtime=runtime,
            cwd=pane.cwd,
            source=SessionSource.ADOPTED,
            pane=PaneRef(pane.socket, pane.pane_id),
            tmux_session=pane.session_name,
            hook_token_hash=None,
            auto_approve=False,
            created_at=datetime.now(UTC),
            # Only on adoption. A later TUI redraw is not evidence of a new turn.
            activity_at=datetime.fromtimestamp(pane.activity, UTC) if pane.activity else None,
            server_id=pane.server_id or None,
        )

    def reconcile(self) -> bool:
        svc = self.service
        # Records first, panes second: a session created while this runs is not in `records`, so its
        # pane cannot be missing from `panes` and it is never dropped as gone.
        generation = svc.launch_generation()
        records = svc.repo.list()
        sockets = dict.fromkeys([svc.config.socket, *svc.config.adopt_sockets])
        panes: list[PaneInfo] = []
        seen: set[tuple[str, str]] = set()
        for pane in (p for socket in sockets for p in svc.tmux.list_panes(socket)):
            key = (pane.server or pane.socket, pane.pane_id)
            if key not in seen:  # the same server reached under two names is scanned once
                seen.add(key)
                panes.append(pane)
        listed = {(p.socket, p.pane_id): p for p in panes}
        self._panes = {key: p for key, p in listed.items() if not p.dead}
        self._protected &= {(p.socket, p.pane_id, p.pid) for p in self._panes.values()}
        changed = False

        self._deferred.clear()
        known: set[tuple[str, str]] = set()
        launched_sessions = {
            (r.pane.socket, r.tmux_session)
            for r in records
            if r.source == SessionSource.LAUNCHED and not r.interrupted_at
        }
        for record in records:
            key = (record.pane.socket, record.pane.pane_id)
            found = listed.get(key)
            if record.interrupted_at and not (found and found.dead):
                continue  # waits to be resumed; a new server's pane of the same id is not its
            # Startup owns its record through the success check or rollback. A scan overlapping
            # that interval may still observe established live panes, but cannot settle an exit.
            live = found and not found.dead and (not record.server_id or record.server_id == found.server_id)
            if generation is None or svc.launch_generation() != generation:
                if not live:
                    self._deferred.add(record.id)
                continue
            if live and found:
                if record.source == SessionSource.ADOPTED and self._should_release_adopted(
                    record, found, launched_sessions
                ):
                    lock = self.input_lock(record.id)
                    if not lock.acquire(blocking=False):
                        self._deferred.add(record.id)
                        continue
                    try:
                        current = svc.repo.get(record.id)
                        if (
                            current is not None
                            and current.source == SessionSource.ADOPTED
                            and current.pane == record.pane
                        ):
                            logger.info(
                                "releasing adopted session %s (%s) on pane %s",
                                current.id,
                                current.name,
                                current.pane.pane_id,
                            )
                            svc.forget(current.id)
                            self._captured.pop(current.id, None)
                            changed = True
                    finally:
                        lock.release()
                    continue
                known.add(key)
                server = found.server_id
                if server and not record.server_id:  # learnt here for a session that predates it
                    record.server_id = server
                    svc.repo.upsert(record)
                if launched(record, found) and found.remain not in ("failed", "on"):
                    prot_key = (found.socket, found.pane_id, found.pid)
                    if prot_key not in self._protected:
                        svc.tmux.keep_failed(found)
                        self._protected.add(prot_key)
                continue
            if found is None and self._still_there(record):
                known.add(key)
                continue
            lock = self.input_lock(record.id)
            if not lock.acquire(blocking=False):  # input or archive may itself be waiting for a tick
                self._deferred.add(record.id)
                continue
            try:
                if settle_exit(svc, record, found, self._seen_servers.get(record.pane.socket), generation):
                    changed = True
                    self._captured.pop(record.id, None)
                else:
                    self._deferred.add(record.id)
            finally:
                lock.release()

        # Decide missing panes against the last sighting before learning any replacement server.
        self._seen_servers.update((p.socket, p.server_id) for p in panes if p.server_id)
        binaries = {rt.config.binary: rt.name for rt in svc.runtimes.values() if rt.config.adopt}
        # Re-read before adopting: a session started meanwhile owns its pane already.
        current_records = svc.repo.list()
        known |= {(r.pane.socket, r.pane.pane_id) for r in current_records if not r.interrupted_at}
        launched_sessions |= {
            (r.pane.socket, r.tmux_session)
            for r in current_records
            if r.source == SessionSource.LAUNCHED and not r.interrupted_at
        }
        for pane in self._panes.values():
            if (pane.socket, pane.pane_id) in known:
                continue
            # A launch can expose a pane before its record, even through a socket alias. Retry discovery
            # on a fresh scan. Neither its name nor a failed lookup proves that a pane is external.
            if generation is None or svc.launch_generation() != generation:
                break
            if pane.socket == svc.config.socket and pane.session_name.startswith(LAUNCHED_PREFIX):
                outcome = self._restore(pane, generation)
                if outcome == "restored":
                    changed = True
                    continue
                if outcome == "skip":
                    continue
            if (pane.socket, pane.session_name) in launched_sessions:
                continue
            runtime = binaries.get(pane.command)
            if runtime:
                candidate = self._adopted_record(pane, runtime)
                # Even a pane id and pid together can recur after a restart. Keep any prior conversation.
                if svc.repo.get(candidate.id) is not None or svc.launch_generation() != generation:
                    continue
                logger.info("adopting %s pane %s in %s", runtime, pane.pane_id, pane.session_name)
                svc.repo.upsert(candidate)
                changed = True
        return changed

    def _should_release_adopted(
        self, record: SessionRecord, pane: PaneInfo, launched_sessions: set[tuple[str, str]]
    ) -> bool:
        """Drop an adopted record (leaving its pane running) when its runtime opted out of adoption or
        when the pane was moved inside an active muxtower-launched tmux session."""
        runtime = self.service.runtime_of(record)
        if runtime is not None and not runtime.config.adopt:
            return True
        return (pane.socket, pane.session_name) in launched_sessions

    def _still_there(self, record: SessionRecord) -> bool:
        """Whether a session's pane, not listed, still runs when asked for directly: muxtower's own by the
        id it carries, one adopted by its server being the same one."""
        svc = self.service
        marks = svc.tmux.launch_marks(record.pane)
        if marks is None:
            return False
        if record.source == SessionSource.LAUNCHED:
            there = ours(marks) == record.id
        else:
            there = record.server_id is not None and svc.tmux.server_id(record.pane.socket) == record.server_id
        if there:
            logger.warning(
                "session %s (%s): its pane %s was not listed but still runs: kept", record.id, record.name,
                record.pane.pane_id,
            )  # fmt: skip
        return there

    def _restore(self, pane: PaneInfo, generation: int) -> Literal["restored", "skip", "not_ours"]:
        """A pane muxtower started whose session is missing, or kept as interrupted while it runs on: its
        session again, under its own id. Only "not_ours" allows adoption as an external session."""
        svc = self.service
        # A cached decision may defer another check, never authorize adoption.
        seen = (pane.server or pane.socket, pane.pane_id, pane.pid, pane.session_name, pane.command)
        if time.monotonic() - self._skipped.get(seen, -ASK_AGAIN_SECONDS) < ASK_AGAIN_SECONDS:
            return "skip"
        marks = svc.tmux.launch_marks(PaneRef(pane.socket, pane.pane_id))
        if marks is None or marks.session_name != pane.session_name:
            return "skip"  # gone or changed since the listing
        session_id = ours(marks)
        if session_id is None:
            if not any(rt.config.adopt and rt.config.binary == pane.command for rt in svc.runtimes.values()):
                self._skipped[seen] = time.monotonic()
            return "not_ours"
        record = svc.repo.get(session_id)
        if record is not None and not record.interrupted_at:
            if record.pane == PaneRef(pane.socket, pane.pane_id):
                return "skip"  # launch() persisted this exact pane after our `known` snapshot
            # Its record has another pane, which is listed (else it would have been asked for): leave both.
            self._skipped[seen] = time.monotonic()
            logger.warning("pane %s carries session %s, which runs in %s", pane.pane_id, session_id, record.pane)
            return "skip"
        runtime = runtime_started(marks.start_command, svc.runtimes)
        if runtime is None:
            self._skipped[seen] = time.monotonic()
            return "skip"
        server = svc.tmux.server_id(pane.socket)
        if record is None:
            names = svc.names.offered(session_id, "") if svc.names else []
            created = datetime.fromtimestamp(marks.created, UTC) if marks.created else datetime.now(UTC)
            record = SessionRecord(
                id=session_id, name=names[0].name if names else display_name(pane), runtime=runtime.name,
                cwd=pane.cwd, source=SessionSource.LAUNCHED, pane=PaneRef(pane.socket, pane.pane_id),
                tmux_session=pane.session_name, hook_token_hash=None, auto_approve=False, created_at=created,
            )  # fmt: skip
        if raw_account := marks.env.get(ACCOUNT_MARK):
            try:
                account = AccountBinding.model_validate_json(raw_account)
            except ValueError:
                logger.warning("pane %s has invalid account launch marks", pane.pane_id)
                return "skip"
            if account.runtime != runtime.name or (record.account is not None and record.account != account):
                logger.warning("pane %s has inconsistent account launch marks", pane.pane_id)
                return "skip"
            record.account = account
        record.pane, record.tmux_session = PaneRef(pane.socket, pane.pane_id), pane.session_name
        record.server_id, record.interrupted_at, record.sleeping = server, None, False
        # The token its process holds; a pane an older muxtower started also has it in tmux's environment.
        held = svc.tmux.agent_env(PaneRef(pane.socket, pane.pane_id), (HOOK_TOKEN_ENV, MCP_TOKEN_ENV))
        token = held.get(HOOK_TOKEN_ENV) or marks.env.get(HOOK_TOKEN_ENV)
        if svc.launch_generation() != generation:
            return "skip"
        logger.warning(
            "session %s (%s): its pane %s still runs, but its session was missing or interrupted: restored",
            session_id, record.name, pane.pane_id,
        )  # fmt: skip
        svc.restore(record, runtime, token, MCP_TOKEN_ENV in held or MCP_TOKEN_ENV in marks.env)
        return "restored"
