"""Account login attempts are machine-local and held only in memory."""

import asyncio
import logging
import time
from collections.abc import Mapping
from dataclasses import dataclass
from threading import Lock
from uuid import uuid4

from muxtower.agents.account_launch import AccountLaunch
from muxtower.agents.account_login.models import AccountLoginInfo, LoginAttempt, LoginScreen
from muxtower.agents.account_login.ports import LoginTerminal
from muxtower.agents.account_models import AccountBinding
from muxtower.agents.logins.ports import LoginStatus
from muxtower.agents.logins.registry import LOGIN_ADAPTERS
from muxtower.errors import Conflict, Invalid, NotFound, Unavailable
from muxtower.runtimes.spec import RuntimeConfig
from muxtower.terminal.ports import PaneRef

logger = logging.getLogger("muxtower.account_login")


@dataclass
class Attempt:
    id: str
    deadline: float
    pane: PaneRef | None = None
    result: LoginScreen | None = None

    @property
    def socket(self) -> str:
        return f"mxt-login-{self.id}"


class AccountLogins:
    def __init__(
        self, accounts: AccountLaunch, runtimes: Mapping[str, RuntimeConfig], terminal: LoginTerminal, timeout: float
    ) -> None:
        self.accounts = accounts
        self.runtimes = runtimes
        self.terminal = terminal
        self.timeout = timeout
        self._attempts: dict[str, Attempt] = {}
        self._previous: dict[str, Attempt] = {}
        self._lock = Lock()
        self._closed = False

    def _resolve(self, runtime: str, account: str) -> tuple[RuntimeConfig, AccountBinding]:
        entry = self.accounts.entries.get(account)
        if not entry or entry.runtime != runtime or runtime not in self.runtimes:
            raise NotFound("configured account not found")
        spec = self.runtimes[runtime]
        if not spec.login_command or not spec.account_home_env:
            raise Conflict("this account has no login command")
        root = entry.config_dir
        try:
            if root.resolve() != root or (root.exists() and not root.is_dir()):
                raise Conflict("the account login folder has changed")
        except (OSError, RuntimeError):
            raise Conflict("the account login folder is unavailable") from None
        binding = self.accounts.resolve(spec, account, None)
        assert binding is not None
        return spec, binding

    @staticmethod
    def _check(spec: RuntimeConfig, binding: AccountBinding) -> LoginStatus:
        assert spec.login_check
        return LOGIN_ADAPTERS[spec.login_check].check(binding.root, time.time())

    def list(self) -> list[AccountLoginInfo]:
        result = []
        for account in self.accounts.entries.values():
            try:
                spec, binding = self._resolve(account.runtime, account.id)
            except Conflict:
                result.append(
                    AccountLoginInfo(
                        id=account.id,
                        runtime=account.runtime,
                        label=account.label or account.id,
                        status=LoginStatus.UNREADABLE,
                    )
                )
            else:
                result.append(
                    AccountLoginInfo(
                        id=binding.id,
                        runtime=binding.runtime,
                        label=binding.label,
                        status=self._check(spec, binding),
                    )
                )
        return result

    def start(self, runtime: str, account: str) -> LoginAttempt:
        with self._lock:
            if self._closed:
                raise Unavailable("account login is shutting down")
            spec, binding = self._resolve(runtime, account)
            if current := self._attempts.get(account):
                if self._active(current, spec, binding):
                    return LoginAttempt(id=current.id)
                # A concurrent viewer can still read the result when someone retries.
                self._previous[account] = current
            attempt = Attempt(uuid4().hex, time.monotonic() + self.timeout)
            self._attempts[account] = attempt
            assert spec.login_command and spec.account_home_env
            try:
                attempt.pane = self.terminal.start(
                    attempt.socket, self.accounts.home, spec.login_command,
                    {spec.account_home_env: str(binding.root)}, tuple(spec.auth_overrides),
                )  # fmt: skip
            except Unavailable:
                # A timed-out tmux request may still have started the pane.
                self.terminal.stop(attempt.socket, None)
                raise
            return LoginAttempt(id=attempt.id)

    def _active(self, attempt: Attempt, spec: RuntimeConfig, binding: AccountBinding) -> bool:
        if attempt.result is not None:
            return False
        expired = time.monotonic() >= attempt.deadline
        if not expired and attempt.pane and self.terminal.running(attempt.pane):
            return True
        self.terminal.stop(attempt.socket, attempt.pane)
        attempt.pane = None
        attempt.result = LoginScreen(status=self._check(spec, binding), timed_out=expired)
        return False

    def _attempt(self, runtime: str, account: str, attempt_id: str) -> tuple[Attempt, bool]:
        spec, binding = self._resolve(runtime, account)
        attempt = self._attempts.get(account)
        if attempt is None or attempt.id != attempt_id:
            attempt = self._previous.get(account)
        if attempt is None or attempt.id != attempt_id:
            raise NotFound("account login attempt not found")
        return attempt, self._active(attempt, spec, binding)

    def screen(self, runtime: str, account: str, attempt_id: str) -> LoginScreen:
        with self._lock:
            attempt, active = self._attempt(runtime, account, attempt_id)
            if active:
                assert attempt.pane
                return LoginScreen(screen=self.terminal.screen(attempt.pane))
            assert attempt.result
            return attempt.result

    def send(self, runtime: str, account: str, attempt_id: str, code: str) -> None:
        if not 0 < len(code) <= 4096 or not code.isprintable():
            raise Invalid("expected a single line of up to 4096 characters")
        with self._lock:
            attempt, active = self._attempt(runtime, account, attempt_id)
            if not active:
                raise Conflict("the login command has ended")
            assert attempt.pane
            self.terminal.send(attempt.pane, code)

    def reap(self) -> None:
        with self._lock:
            for account, attempt in self._attempts.items():
                if attempt.result is not None:
                    continue
                entry = self.accounts.entries[account]
                try:
                    try:
                        spec, binding = self._resolve(entry.runtime, account)
                    except Conflict:
                        self.terminal.stop(attempt.socket, attempt.pane)
                        attempt.pane = None
                        attempt.result = LoginScreen(status=LoginStatus.UNREADABLE)
                    else:
                        self._active(attempt, spec, binding)
                except Unavailable as exc:
                    logger.warning("account login cleanup will retry: %s", exc)

    async def run_loop(self) -> None:
        while True:
            await asyncio.sleep(1)
            await asyncio.to_thread(self.reap)

    def close(self) -> None:
        with self._lock:
            self._closed = True
            for attempt in self._attempts.values():
                if attempt.result is None:
                    try:
                        self.terminal.stop(attempt.socket, attempt.pane)
                    except Unavailable as exc:
                        logger.warning("account login cleanup failed: %s", exc)
            self._attempts.clear()
            self._previous.clear()
