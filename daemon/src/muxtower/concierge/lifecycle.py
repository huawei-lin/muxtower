"""Starting the concierge, and starting it again in place of a running one: after an upgrade that changed how it
is started (`LAUNCH`), and when a setting it starts with changes. A new one always starts first; only once it runs
is the one before archived (end + keep: its conversation stays under Archived), so a start that fails (its agent
not installed, its login lapsed) leaves the running one as it was, never none."""

import logging
from collections.abc import Callable
from dataclasses import replace
from typing import Any

from muxtower.auth.service import TokenService
from muxtower.concierge.launch import choose, command, first_prompt, restarted
from muxtower.concierge.pending import PendingStart
from muxtower.concierge.ports import ConciergeState, ConciergeStore
from muxtower.concierge.prompt import INSTRUCTIONS
from muxtower.concierge.stamp import launch_stamp, legacy_stamp
from muxtower.concierge.verified import Run, notice_text, run_version, unverified
from muxtower.config import ConciergeSettings
from muxtower.errors import Conflict, Invalid, NotFound, Unavailable
from muxtower.runtimes.concierge_config import ConciergeConfig
from muxtower.runtimes.spec import Runtime
from muxtower.sessions.directory import SessionDirectory
from muxtower.sessions.models import Session
from muxtower.sessions.service import SessionService, guarded_tools

logger = logging.getLogger("muxtower.concierge")

# How it is started now: 2 on its runtime's [concierge], with its own session token; 3 guarded by its hooks (Claude
# in Chrome off, nothing asked: `dontAsk`, the owner's settings files ignored). A concierge started before is
# started again, once, when the daemon is upgraded past it. A change to what confines it (the guard, its runtime's
# [concierge]) needs no raise here: the launch stamp (`stamp.py`) holds them too. A new muxtower tool changes neither:
# it reaches the running one's guard file in place (`keep_guard`).
LAUNCH = 3
# The device token concierges reached MCP with before launch 2 (a device's name, not a secret), and the file that
# held it: revoked and removed once (`retire_token`).
OLD_TOKEN = "concierge"  # noqa: S105
OLD_MCP_FILE = "mcp.json"
# The default name before 0.1.331: a concierge started under it while the owner had set none is renamed by a start.
OLD_DEFAULT_NAME = "Assistant"
RELAUNCH_KEYS = frozenset({"concierge.runtime", "concierge.model", "concierge.name", "concierge.remote_control"})
FAILED = (Conflict, Invalid, NotFound, Unavailable)


def retire_token(tokens: TokenService, store: ConciergeStore, state: ConciergeState) -> None:
    """Revokes the device token concierges before launch 2 reached MCP with, and removes the file that held it,
    once: when a concierge runs without it, or the concierge is off."""
    if state.token_retired:
        return
    tokens.revoke(OLD_TOKEN)
    store.remove_private(OLD_MCP_FILE)
    state.token_retired = True
    store.save(state)


class ConciergeStarts:
    def __init__(
        self,
        settings: ConciergeSettings,
        sessions: SessionService,
        directory: SessionDirectory,
        tokens: TokenService,
        store: ConciergeStore,
        state: ConciergeState,
        archive: Callable[[str], Any],
        version: str,
    ) -> None:
        self.settings = settings  # the daemon's own: a `now` change is read at the next start
        self.sessions = sessions
        self.directory = directory
        self.tokens = tokens
        self.store = store
        self.state = state  # the service's: saved whole
        self.archive = archive  # archives a session (end + keep)
        self.version = version
        # Whether a runtime's agent is installed here: which runtime an automatic `concierge.runtime` picks.
        self.available: Callable[[Runtime], bool] = lambda _runtime: True
        # Tells the owner (the app: an Inbox item) the agent is not the version its confinement was checked on.
        self.unverified: Callable[[str], object] = lambda _text: None
        self.ask_version: Run = run_version
        # Whether the owner set `concierge.name` (the config file, or the app): one set is never replaced by a default.
        self.name_given: Callable[[], bool] = lambda: True
        self._name_noted = False
        self.pending = PendingStart(sessions, archive)

    def ensure(self) -> bool:
        """Blocking. Starts the concierge if none runs; True when one started. An interrupted one waits to be
        resumed (the owner's to start again or let go), unless it was started before LAUNCH (with a device token, or
        less confined), or under a confinement other than today's (its launch stamp, `stamp.py`): that one, running
        or interrupted, is replaced, once, by a new one (`relaunch`: it is archived, not resumed), tried again each
        time until the new one starts."""
        self._note_name()
        running = self.state.session_id
        record = self.sessions.repo.get(running) if running else None
        if running and record:
            self.directory.concierge_id = running
            runtime = self.sessions.runtimes.get(record.runtime)
            current = self._stamp(runtime)
            if self.state.launch == LAUNCH and self.state.stamp != current:
                self._adopt_legacy(running, runtime, current)
            stale = self.state.launch != LAUNCH or self.state.stamp != current
            if stale:
                return self.relaunch(f"the upgrade to v{self.version}")
            if self.launched_name() != self.settings.name:  # its title is given at launch only: a new one has it
                return self.relaunch(f"its new name, {self.settings.name}")
            self.keep_guard(running, runtime)
            return False
        self._start(None)
        return True

    def keep_guard(self, session_id: str, runtime: Runtime | None) -> None:
        """The running concierge's guard file holds today's muxtower tools: its runtime's patterns expanded to their
        exact names (`guarded_tools`), which a new muxtower tool changes while its confinement stays. Brought to
        them in place (`SessionService.update_guard`: the guard reads the file on every call, and never finds it
        half written or missing), logged; never started again for it. Its command line keeps what it allowed:
        Claude Code's `--allowedTools=mcp__muxtower` is the whole server, so the new tool is usable at once. Read
        at each `ensure` (one small file), never remembered: a file changed or removed since is put right without
        a restart."""
        if runtime is None:
            return
        try:
            allowed = guarded_tools(runtime.for_concierge(), True, self.sessions.muxtower_tools)
        except Conflict:
            return  # no guard on this runtime: its stamp starts it again
        if allowed is None:
            return
        try:
            changed = self.sessions.update_guard(session_id, allowed)
        except OSError as exc:
            logger.warning("could not update the concierge's tool guard; it keeps the tools it had: %s", exc)
            return
        if changed is not None:
            added, removed = changed
            logger.info(
                "concierge %s: its tool guard now allows %s; no longer %s",
                session_id,
                ", ".join(added) or "nothing new",
                ", ".join(removed) or "nothing dropped",
            )

    def _adopt_legacy(self, session_id: str, runtime: Runtime | None, current: str) -> None:
        """A concierge started by a release whose stamp held its tools expanded (`stamp.legacy_stamp`), under the
        confinement of today: it takes today's stamp, and is not started again."""
        # The stored stamp binds the launched list: a changed file never matches.
        if self.state.stamp != legacy_stamp(LAUNCH, runtime, self.sessions.guard_of(session_id)):
            return
        self.state.stamp = current
        self.store.save(self.state)
        logger.info("concierge %s keeps running: its launch stamp no longer holds muxtower's tool names", session_id)

    def launched_name(self) -> str:
        """The name the running concierge was started with: kept since 0.1.331; before, the name set then, which
        is today's if the owner set one (a change since would have started it again), else the old default."""
        if self.state.name is not None:
            return self.state.name
        return self.settings.name if self.name_given() else OLD_DEFAULT_NAME

    def _note_name(self) -> None:
        """Once a daemon run: a name the owner set to the old default stays theirs, said in the log."""
        if self._name_noted:
            return
        self._name_noted = True
        if self.settings.name == OLD_DEFAULT_NAME and self.name_given():
            logger.warning("concierge.name is set to %s; the default is now Concierge", OLD_DEFAULT_NAME)

    def stop(self) -> bool:
        """Blocking. The owner turned it off (`concierge.enabled` set false): the one running, or interrupted, is
        archived (ended, its conversation kept), and nothing points at it any longer. True when one was."""
        running = self.state.session_id
        if not running:
            return False
        if self.sessions.repo.get(running):
            self.directory.concierge_id = None  # no longer the concierge (which is never archived, only restarted)
            try:
                self.archive(running)
            except FAILED as exc:
                self.directory.concierge_id = running
                logger.warning("could not archive the concierge %s, turned off: %s", running, exc)
                return False
            logger.info("concierge %s archived: turned off", running)
        self.state.session_id = None
        watching = (self.state.watched, self.state.names, self.state.seen, self.state.cursors, self.state.told)
        for kept in watching:
            kept.clear()  # one started again later begins with nothing watched, as its conversation does
        self.store.save(self.state)
        self.directory.concierge_id = None
        retire_token(self.tokens, self.store, self.state)
        return True

    def relaunch(self, why: str) -> bool:
        """Blocking. Starts a new concierge, telling it `why` so that it tells the owner; only once it runs is the
        one before archived and everything pointed at the new one. One that does not start leaves the running
        one as it is, logged. True when it started."""
        before = self.state.session_id
        try:
            session = self._start(restarted(why))
        except FAILED as exc:
            logger.warning("could not start the concierge again for %s; the one running stays: %s", why, exc)
            return False
        if before and before != session.id:
            try:
                self.archive(before)
            except FAILED as exc:
                logger.warning("could not archive the concierge before %s: %s", session.id, exc)
        return True

    def _start(self, message: str | None) -> Session:
        cfg = self.settings
        runtime = choose(self.sessions.runtimes, cfg.runtime, self.available)
        host = runtime.config.concierge
        if host is None:  # `choose` picks only a runtime that has one
            raise Conflict(f"{runtime.name} cannot host the concierge")
        self._check_version(runtime.config.binary, host)
        file = self.store.write_private("instructions.md", INSTRUCTIONS) if host.instructions_args else None
        args = command(
            host, model=cfg.model, instructions=file, name=cfg.name, reachable=cfg.remote_control, extra=cfg.args
        )
        cwd = cfg.cwd.expanduser()
        cwd.mkdir(parents=True, exist_ok=True)
        prompt = first_prompt(None if file else INSTRUCTIONS, message)
        stamp = self._stamp(runtime)  # before it starts: what it is started with
        with self.pending.starting() as candidate:
            session = self.sessions.start_concierge(candidate, runtime.name, str(cwd), cfg.name, args, prompt=prompt)
            # Keep the previous identity until both startup and persistence succeed.
            self.store.save(replace(self.state, session_id=session.id, launch=LAUNCH, stamp=stamp, name=cfg.name))
            self.state.stamp, self.state.name = stamp, cfg.name
            self.state.launch, self.state.session_id = LAUNCH, session.id
            self.directory.concierge_id = session.id
        logger.info("concierge started as session %s", session.id)
        retire_token(self.tokens, self.store, self.state)
        return session

    def _stamp(self, runtime: Runtime | None) -> str:
        return launch_stamp(LAUNCH, runtime)

    def _check_version(self, binary: str, host: ConciergeConfig) -> None:
        """Never stops the start: logged, and the owner told once a version."""
        installed = unverified(binary, host, self.ask_version)
        if installed is None or installed == self.state.version_noticed or host.verified is None:
            return
        try:
            self.unverified(notice_text(binary, installed, host.verified))
        except Exception:  # noqa: BLE001 - the notice is a courtesy; the concierge starts all the same
            logger.exception("could not tell the owner about the concierge's agent version")
            return
        self.state.version_noticed = installed
        self.store.save(self.state)
