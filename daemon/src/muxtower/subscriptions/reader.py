"""This machine's plans, read every five minutes while the hub's setting is on.

For HTTP providers each poll reads the Default login and configured accounts from their own folders.
An expired token or one with less than two minutes left is left to its CLI to renew. A failure keeps
the last reading with its time. Configured logins that cannot be read say why (PlanLogin).
The optional native CLI manages its own credentials. A failure clears its report because the profile
may have signed out. Switching off clears every report.
"""

import asyncio
import logging
import threading
from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta

from muxtower.subscriptions.models import LoginState, PlanLogin, PlanReport, PlanReports, Provider
from muxtower.subscriptions.parse import (
    account_key,
    claude_org,
    claude_windows,
    codex_plan,
    codex_windows,
    limited_by,
)
from muxtower.subscriptions.ports import ClaudeLogin, CodexLogin, LoginPort, NoPlan, PlanApiPort
from muxtower.subscriptions.sources import DEFAULTS, Keep, PlanSource, ask, missing, read_login, who

logger = logging.getLogger("muxtower.plan_usage")

POLL_SECONDS = 300.0
MARGIN = timedelta(minutes=2)  # a token with less left than this is not used


class PlanReader:
    def __init__(
        self, logins: LoginPort, api: PlanApiPort, enabled: Callable[[], bool],
        clock: Callable[[], datetime] = lambda: datetime.now(UTC), accounts: Sequence[PlanSource] = (),
        native: Callable[[datetime], PlanReport | None] | None = None,
    ) -> None:  # fmt: skip
        self.logins = logins
        self.api = api
        self.enabled = enabled  # blocking (a node reads whether it is one): called off the event loop
        self.clock = clock
        self.native = native
        self._next_native: datetime | None = None
        self.sources = (*DEFAULTS, *accounts)
        if native is not None:
            self.sources += (PlanSource(Provider.ANTIGRAVITY),)
        self.changed: list[Callable[[], None]] = []  # after each change, on the polling thread
        self.version = 0  # one more on each change: a node's link sends the reports again (`nodes/session.py`)
        self._lock = threading.Lock()
        self._read: dict[tuple[Provider, str], PlanReport] = {}
        self._states: dict[tuple[Provider, str], LoginState] = {}  # configured accounts not read now
        self._limit: datetime | None = None  # Claude's Default, from a session's rate_limit_event (`limited`)
        self._unsaid = False  # changed outside a poll (`limited`): the listeners are told by the loop's thread
        self._loop: asyncio.AbstractEventLoop | None = None
        self._wake: asyncio.Event | None = None
        self._readers: dict[Provider, Callable[[PlanSource], PlanReport | None]] = {
            Provider.CLAUDE: self._claude,
            Provider.CODEX: self._codex,
            Provider.ANTIGRAVITY: self._native,
        }  # fmt: skip

    def reports(self) -> list[PlanReport]:
        now = self.clock()
        with self._lock:
            read, event_limit = dict(self._read), self._limit
        reports = []
        for (provider, account_id), report in sorted(read.items()):
            event = event_limit if provider == Provider.CLAUDE and not account_id else None
            until = max((u for u in (limited_by(report.windows), event) if u is not None and u > now), default=None)
            reports.append(report.model_copy(update={"limited_until": until}))
        return reports

    def login_states(self) -> list[PlanLogin]:
        """Configured accounts not read now, and why; an idle one only while there is no reading of it."""
        with self._lock:
            states, read = dict(self._states), set(self._read)
        return [
            PlanLogin(
                provider=s.provider,
                account_id=s.account_id,
                account_label=s.label or s.account_id,
                runtime=s.runtime or "",
                state=states[s.key],
            )  # fmt: skip
            for s in self.sources
            if s.account_id and s.key in states and not (states[s.key] is LoginState.IDLE and s.key in read)
        ]

    def told(self) -> PlanReports:
        """What the hub is told (`plan_usage`)."""
        reports = self.reports()
        original = {Provider.CLAUDE, Provider.CODEX}
        return PlanReports(
            reports=[r for r in reports if r.provider in original],
            additional=[r for r in reports if r.provider not in original],
            logins=self.login_states(),
        )

    # --- reading (blocking) --------------------------------------------------------------------

    def tick(self) -> None:
        """One poll when the setting is on; when off, forgets what it read."""
        with self._lock:
            unsaid, self._unsaid = self._unsaid, False
        if unsaid:
            self._changed()
        if not self.enabled():
            with self._lock:
                had = bool(self._read) or bool(self._states) or self._limit is not None
                self._read, self._states, self._limit = {}, {}, None
            if had:
                self._changed()
            return
        self.poll()

    def poll(self) -> None:
        before = self.version
        for source in self.sources:
            keep, report, state = self._poll_one(source)
            self._note(source, state)
            with self._lock:
                if self._states.get(source.key) != state:
                    if state is None:
                        self._states.pop(source.key, None)
                    else:
                        self._states[source.key] = state
                    self.version += 1
                if keep:
                    continue
                if report is None:
                    if self._read.pop(source.key, None) is None:
                        continue
                else:
                    self._read[source.key] = report
                self.version += 1
        if self.version != before:
            self._changed()

    def limited(self, refused: bool, until: datetime | None) -> None:
        """A Claude session here (Default) was refused for the plan's limit (until then), or let through
        again. Called under its source's lock: only noted here; the loop reads again and tells the listeners."""
        now = self.clock()
        limit = until if refused and until is not None and until > now else None
        with self._lock:
            if limit == self._limit or (refused and limit is None):
                return
            self._limit = limit
            self.version += 1
            self._unsaid = True
        self.wake()

    def _changed(self) -> None:
        for listener in self.changed:
            try:
                listener()
            except Exception:
                logger.exception("plan usage: a listener failed")

    def _note(self, source: PlanSource, state: LoginState | None) -> None:
        """A configured account's login state, logged once each time it changes (never on every poll)."""
        with self._lock:
            before = self._states.get(source.key)
        if not source.account_id or before == state:
            return
        if state is None:
            logger.info("plan usage: %s is read again", source.name)
        else:
            logger.info("plan usage: %s is not read: its login is %s", source.name, state)

    def _poll_one(self, source: PlanSource) -> tuple[bool, PlanReport | None, LoginState | None]:
        """(keep the last reading, the new one, the configured account's login state)."""
        read = self._readers[source.provider]  # every Provider has one: a KeyError, one added without a reader
        try:
            return False, read(source), None
        except Keep as keep:
            return keep.drop is False, None, keep.state if source.account_id else None

    def _usable(self, source: PlanSource, expires_at: datetime | None, refreshable: bool) -> None:
        """Raises Keep when the token is not to be used now: its CLI renews it (idle), or, for a configured
        account with nothing to renew it with, it has expired (that reading goes: sign in again)."""
        if expires_at is None or expires_at - self.clock() >= MARGIN:
            return
        logger.debug("plan usage: %s's sign-in expires within %s; kept the last reading", source.name, MARGIN)
        if source.account_id and not refreshable and expires_at <= self.clock():
            raise Keep(LoginState.EXPIRED, drop=True)
        raise Keep(LoginState.IDLE)

    def _native(self, source: PlanSource) -> PlanReport | None:
        if self.native is None or source.account_id is not None or source.root is not None:
            return None
        # The hub may have switched off while another provider was being read.
        now = self.clock()
        if self._next_native is not None and now < self._next_native:
            raise Keep()  # another provider woke the loop
        if not self.enabled():
            return None
        self._next_native = now + timedelta(seconds=POLL_SECONDS)
        report = self.native(now)
        return report if self.enabled() else None

    def _claude(self, source: PlanSource) -> PlanReport | None:
        login: ClaudeLogin | None = read_login(self.logins.claude, source)
        if login is None:
            missing(source)
            return None
        self._usable(source, login.expires_at, login.refreshable)
        usage, profile = ask(login.token, source, self.api.claude_usage, self.api.claude_profile)
        org = claude_org(profile)
        if org is None:
            logger.info("plan usage: %s's profile names no organization; kept the last reading", source.name)
            raise Keep()
        return who(PlanReport(
            provider=Provider.CLAUDE, account=account_key(Provider.CLAUDE, org), plan=login.plan,
            windows=claude_windows(usage), observed_at=self.clock(),
        ), source)  # fmt: skip

    def _codex(self, source: PlanSource) -> PlanReport | None:
        login: CodexLogin | NoPlan | None = read_login(self.logins.codex, source)
        if isinstance(login, NoPlan):
            return None
        if login is None:
            missing(source)
            return None
        self._usable(source, login.expires_at, login.refreshable)
        (usage,) = ask(login.token, source, lambda token: self.api.codex_usage(token, login.account_id))
        return who(PlanReport(
            provider=Provider.CODEX, account=account_key(Provider.CODEX, login.account_id),
            plan=codex_plan(usage) or login.plan, windows=codex_windows(usage), observed_at=self.clock(),
        ), source)  # fmt: skip

    # --- the loop --------------------------------------------------------------------------------

    async def run_loop(self) -> None:
        self._loop, self._wake = asyncio.get_running_loop(), asyncio.Event()
        while True:
            self._wake.clear()
            await asyncio.to_thread(self.tick)
            try:
                await asyncio.wait_for(self._wake.wait(), POLL_SECONDS)
            except TimeoutError:
                pass

    def wake(self) -> None:
        """From any thread: poll now (the setting changed)."""
        if self._loop is not None and self._wake is not None:
            self._loop.call_soon_threadsafe(self._wake.set)
