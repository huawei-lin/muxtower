"""This machine's plans, read every five minutes from the providers with the CLIs' own sign-ins.

Each poll reads the sign-ins again (`credentials.py`) and keeps them only for the poll: the Default login of each
provider (the CLI's own folder) and each configured account of a runtime with plans (`PlanSource`, from
`[[accounts]]`: its own folder). A token that has expired, or expires within two minutes, is not used: the CLI
signs in again itself (never this: a refresh here would sign Claude Code out), and the last reading stays, with
its time. Anything that fails keeps the last reading too, and is logged without the token. A Default login not
signed in here is left out; a configured account that cannot be read says why (`PlanLogin`: missing, expired,
unreadable, or idle until its CLI renews its token), logged once each time that changes. While the setting is off
nothing is read and nothing is kept (a node follows its hub's setting: `nodes/client.py`)."""

import asyncio
import logging
import threading
from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta

from muxtower.subscriptions.models import LoginState, PlanLogin, PlanReport, PlanReports, Provider
from muxtower.subscriptions.parse import (
    account_key,
    antigravity_windows,
    claude_org,
    claude_windows,
    codex_plan,
    codex_windows,
    limited_by,
)
from muxtower.subscriptions.ports import (
    AntigravityLogin,
    ClaudeLogin,
    CodexLogin,
    LoginPort,
    NoPlan,
    PlanApiPort,
    Secret,
)
from muxtower.subscriptions.sources import DEFAULTS, Keep, PlanSource, ask, missing, read_login, who

logger = logging.getLogger("muxtower.plan_usage")

POLL_SECONDS = 300.0
MARGIN = timedelta(minutes=2)  # a token with less left than this is not used


class PlanReader:
    def __init__(
        self, logins: LoginPort, api: PlanApiPort, enabled: Callable[[], bool],
        clock: Callable[[], datetime] = lambda: datetime.now(UTC), accounts: Sequence[PlanSource] = (),
    ) -> None:  # fmt: skip
        self.logins = logins
        self.api = api
        self.enabled = enabled  # blocking (a node reads whether it is one): called off the event loop
        self.clock = clock
        self.sources = (*DEFAULTS, *accounts)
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
            Provider.ANTIGRAVITY: self._antigravity,
        }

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
        return PlanReports(reports=self.reports(), logins=self.login_states())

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

    def _antigravity(self, source: PlanSource) -> PlanReport | None:
        login: AntigravityLogin | None = read_login(self.logins.antigravity, source)
        if login is None:
            missing(source)
            return None
        (usage,) = ask(Secret(""), source, lambda _: self.api.antigravity_usage(login.binary))
        if usage is None:
            missing(source)
            return None
        windows = antigravity_windows(usage)
        if not windows:
            logger.info("plan usage: %s returned no quota windows; kept the last reading", source.name)
            raise Keep()
        return who(
            PlanReport(
                provider=Provider.ANTIGRAVITY,
                account=account_key(Provider.ANTIGRAVITY, login.account_id),
                plan=None,
                windows=windows,
                observed_at=self.clock(),
            ),
            source,
        )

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
