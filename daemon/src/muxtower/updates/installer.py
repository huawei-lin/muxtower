"""The hub updating itself from the app: "Update to X" on its machine page.

Who: any paired device but the local CLI's token (an agent on this machine can read that file; refusing it only
stops a one-line restart, it is no security boundary: such an agent can pair a device of its own, audited).
The protection is the pin: the only release it installs is the one the hub itself announced as newer than the
one it runs, read from PyPI (`UpdateCheck.latest`); the request names nothing else, and never a downgrade.
Never on a node (it follows its hub) or a source checkout; never with an install it cannot update in place
(`eligible.py`). One run at a time, and a minute after a failed one.

The run (`runner.py`) happens in a thread; its state is kept (`update_run`) so the app can follow it and the new
process can say whether it worked: running the version it was to install, the run is done; else it failed. Its
working folder (`<state>/update/<run>`) goes once the new process has looked at it; a failed run's after a day."""

import asyncio
import logging
import shutil
import threading
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

from muxtower import __version__
from muxtower.auth.service import CLI_TOKEN_NAME
from muxtower.errors import Conflict, Forbidden
from muxtower.infra.audit import AuditLog
from muxtower.nodes.update import newer
from muxtower.updates.eligible import Eligibility
from muxtower.updates.install import Install
from muxtower.updates.models import Available, RunState, UpdateRun
from muxtower.updates.ports import RunStore
from muxtower.updates.redact import redact
from muxtower.updates.runner import Runner, recovery
from muxtower.updates.service import CHANGES_URL, UpdateCheck
from muxtower.updates.steps import plan

logger = logging.getLogger("muxtower.updates")

DONE_SHOWN = timedelta(minutes=10)
FAILED_KEPT = timedelta(days=1)
RETRY_AFTER = timedelta(seconds=60)
PRUNE_SECONDS = 3600.0
OPEN = (RunState.FETCHING, RunState.INSTALLING, RunState.VERIFYING, RunState.RESTARTING)


class HubInstaller:
    def __init__(
        self, check: UpdateCheck, install: Install, store: RunStore, work_root: Path, restart: Callable[[], None],
        audit: AuditLog, eligibility: Callable[[], Eligibility], is_node: Callable[[], bool], source: bool,
        runner: Runner | None = None, installed: str = __version__,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        spawn: Callable[[Callable[[], None]], None] | None = None,
    ) -> None:  # fmt: skip
        self.check = check
        self.install = install
        self.store = store
        self.work_root = work_root
        self.restart = restart
        self.audit = audit
        self._eligibility = eligibility
        self.is_node = is_node
        self.source = source
        self.runner = runner or Runner()
        self.installed = installed
        self.clock = clock
        self.spawn = spawn or (lambda work: threading.Thread(target=work, name="hub-update", daemon=True).start())
        self._lock = threading.Lock()
        self._running = False
        self._eligible: Eligibility | None = None

    def eligible(self) -> Eligibility:
        """Read once (it may ask `pipx --version`), when first needed."""
        if self._eligible is None:
            self._eligible = self._eligibility()
        return self._eligible

    # --- what the app reads ----------------------------------------------------------------------

    def available(self) -> Available | None:
        if self.source or self.is_node():
            return None
        latest = self.check.latest()
        if latest is None:
            return None
        cannot = self.eligible().cannot
        return Available(
            latest=latest, can_install=cannot is None, cannot_install=cannot, commands=list(self.install.commands),
            changes_url=CHANGES_URL,
        )  # fmt: skip

    def run(self) -> UpdateRun | None:
        run = self.store.load()
        if run is None or run.state in OPEN:
            return run
        shown = DONE_SHOWN if run.state == RunState.DONE else FAILED_KEPT
        return run if run.finished_at is None or self.clock() - run.finished_at < shown else None

    # --- starting one ----------------------------------------------------------------------------

    def start(self, version: str, device: str) -> UpdateRun:
        if device == CLI_TOKEN_NAME:
            raise Forbidden("update from the app, or run the command on this machine")
        if self.source:
            raise Conflict("this daemon runs from a source checkout: update it with git")
        if self.is_node():
            raise Conflict("a joined computer follows its hub's version")
        with self._lock:
            last = self.store.load()
            if self._running:
                raise Conflict(f"an update to {last.version if last else 'a newer version'} is already running")
            latest = self.check.latest()
            if latest is None or not newer(latest, self.installed):
                raise Conflict(f"nothing to update: {self.installed} is the newest release known")
            if version != latest:
                raise Conflict(f"{latest} is the newest release now, not {version}")
            cannot = self.eligible().cannot
            if cannot is not None:
                raise Conflict(cannot)
            now = self.clock()
            if last and last.state == RunState.FAILED and last.finished_at and now - last.finished_at < RETRY_AFTER:
                raise Conflict("the last update failed a moment ago: try again in a minute")
            run = UpdateRun(
                id=uuid.uuid4().hex[:12], version=version, from_version=self.installed, state=RunState.FETCHING,
                started_at=now, by=device,
            )  # fmt: skip
            self.store.save(run)
            self._running = True
        self.audit.record(device, "update.install", None, f"{self.installed} -> {version}")
        self.prune(keep=run.id)
        self.spawn(lambda: self._perform(run))
        return run

    def _perform(self, run: UpdateRun) -> None:
        try:
            work = self.work_root / run.id
            work.mkdir(parents=True, mode=0o700)
            allowed = self.eligible()
            steps = plan(self.install, allowed.tool, run.version, work, uv=allowed.uv)

            def phase(state: RunState) -> None:
                run.state = state
                self.store.save(run)

            outcome = self.runner.perform(self.install, steps, run.version, work, phase)
            error, rolled_back = outcome.error, outcome.rolled_back
        except Exception as exc:  # noqa: BLE001 - a run never ends without saying so
            logger.exception("update: unexpected failure")
            error, rolled_back = redact(f"unexpected: {type(exc).__name__}: {exc}"), False
        if error is not None:
            self._finish(run, RunState.FAILED, error, rolled_back)
            with self._lock:
                self._running = False
            return
        run.state = RunState.RESTARTING
        self.store.save(run)
        logger.info("update: muxtower %s installed and checked; restarting", run.version)
        logger.warning(
            "update: if muxtower does not come back, put the old version back: %s",
            recovery(Path(self.install.prefix), self.work_root / run.id),
        )
        self.restart()  # the server stops, then `muxtower serve` execs itself (`infra/restart.py`)

    def _finish(self, run: UpdateRun, state: RunState, error: str | None, rolled_back: bool = False) -> None:
        run.state, run.finished_at, run.error, run.rolled_back = state, self.clock(), error, rolled_back
        self.store.save(run)
        detail = run.version if error is None else f"{run.version}: {error[:200]}"
        self.audit.record(run.by, f"update.{state.value}", None, detail)
        if error is not None:
            logger.warning("update to %s failed%s: %s", run.version, " (rolled back)" if rolled_back else "", error)

    # --- after a restart, and tidying ------------------------------------------------------------

    def settle(self) -> None:
        """At start: a run that was restarting is done when this process runs its version; any other open one
        ended with the daemon (it stopped during the update)."""
        run = self.store.load()
        if run is not None and run.state in OPEN:
            if run.state == RunState.RESTARTING and self.installed == run.version:
                self._finish(run, RunState.DONE, None)
            elif run.state == RunState.RESTARTING:
                self._finish(run, RunState.FAILED, f"started again, but runs {self.installed}")
            else:
                self._finish(run, RunState.FAILED, "the daemon stopped during the update")
        self.prune()

    def prune(self, keep: str | None = None) -> None:
        """A done run's folder at once, a failed one's after a day, any other's (an older run) now."""
        if not self.work_root.is_dir():
            return
        last = self.store.load()
        for folder in self.work_root.iterdir():
            if folder.name == keep:
                continue
            if last is not None and folder.name == last.id:
                if self._running:
                    continue  # this process is running it
                if last.state == RunState.FAILED and last.finished_at and self.clock() - last.finished_at < FAILED_KEPT:
                    continue
            shutil.rmtree(folder, ignore_errors=True)

    async def run_loop(self) -> None:
        while True:
            await asyncio.sleep(PRUNE_SECONDS)
            await asyncio.to_thread(self.prune)
