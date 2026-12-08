"""Account login attempts are machine-local and held only in memory."""

import asyncio
import logging
import os
import time
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from secrets import token_hex
from threading import Lock
from uuid import uuid4

from muxtower.agents.account_launch import AccountLaunch
from muxtower.agents.account_login.models import MAX_LOGIN_INPUT, AccountLoginInfo, LoginAttempt, LoginScreen
from muxtower.agents.account_login.ports import LoginTerminal
from muxtower.agents.account_models import AccountBinding
from muxtower.agents.logins.ports import LoginStatus
from muxtower.agents.logins.registry import LOGIN_ADAPTERS
from muxtower.errors import Conflict, Invalid, NotFound, Unavailable
from muxtower.runtimes.spec import RuntimeConfig
from muxtower.terminal.ports import PaneRef

logger = logging.getLogger("muxtower.account_login")
SOCKET_PATH_BYTES = 103  # macOS: 104 with its NUL
TOO_LONG = f"the state folder's path is too long for a login socket (max {SOCKET_PATH_BYTES} bytes)"


@dataclass
class Attempt:
    id: str
    socket: str
    deadline: float
    pane: PaneRef | None = None
    result: LoginScreen | None = None


class AccountLogins:
    def __init__(
        self, accounts: AccountLaunch, runtimes: Mapping[str, RuntimeConfig], terminal: LoginTerminal, timeout: float,
        sockets: Path,
    ) -> None:  # fmt: skip
        self.accounts = accounts
        self.sockets = sockets  # this daemon's own: every socket in it is one of its login servers
        self.runtimes = runtimes
        self.terminal = terminal
        self.timeout = timeout
        self._attempts: dict[str, Attempt] = {}
        self._previous: dict[str, Attempt] = {}
        # One lock per account spans its tmux calls; `_lock` only guards the dicts, so a slow tmux call
        # never holds up another account.
        self._account_locks: dict[str, Lock] = {}
        self._lock = Lock()
        self._closed = False

    def _account_lock(self, account: str) -> Lock:
        with self._lock:
            return self._account_locks.setdefault(account, Lock())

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
        spec, binding = self._resolve(runtime, account)
        with self._account_lock(account):
            with self._lock:
                if self._closed:
                    raise Unavailable("account login is shutting down")
                current = self._attempts.get(account)
            if current is not None:
                if self._active(current, spec, binding):
                    return LoginAttempt(id=current.id)
            attempt = Attempt(uuid4().hex, self._socket(), time.monotonic() + self.timeout)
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
            with self._lock:
                if self._closed:  # shutdown ran while it started: close() could not see it
                    self.terminal.stop(attempt.socket, attempt.pane)
                    raise Unavailable("account login is shutting down")
                if current is not None:
                    # A concurrent viewer can still read the result when someone retries.
                    self._previous[account] = current
                self._attempts[account] = attempt
            return LoginAttempt(id=attempt.id)

    def _socket(self) -> str:
        # Short, for a Unix socket's path has room for about 104 bytes (macOS), 108 (Linux).
        path = str(self.sockets / token_hex(6))
        if len(os.fsencode(path)) > SOCKET_PATH_BYTES:
            raise Unavailable(TOO_LONG)
        return path

    def sweep(self) -> None:
        """At startup: what an earlier run killed outright (SIGKILL, OOM) left in its folder."""
        if len(os.fsencode(str(self.sockets / ("0" * 12)))) > SOCKET_PATH_BYTES:
            logger.warning("%s: account login is unavailable till it is shorter", TOO_LONG)  # not at a first login
        self.terminal.clear(self.sockets)

    def _finish(self, attempt: Attempt, status: LoginStatus, timed_out: bool = False) -> None:
        self.terminal.stop(attempt.socket, attempt.pane)
        attempt.pane = None
        attempt.result = LoginScreen(status=status, timed_out=timed_out)

    def _active(self, attempt: Attempt, spec: RuntimeConfig, binding: AccountBinding) -> bool:
        if attempt.result is not None:
            return False
        expired = time.monotonic() >= attempt.deadline
        if not expired and attempt.pane and self.terminal.running(attempt.pane):
            return True
        self._finish(attempt, self._check(spec, binding), expired)
        return False

    def _attempt(self, account: str, attempt_id: str) -> Attempt:
        with self._lock:
            for attempt in (self._attempts.get(account), self._previous.get(account)):
                if attempt is not None and attempt.id == attempt_id:
                    return attempt
        raise NotFound("account login attempt not found")

    def screen(self, runtime: str, account: str, attempt_id: str) -> LoginScreen:
        spec, binding = self._resolve(runtime, account)
        with self._account_lock(account):
            attempt = self._attempt(account, attempt_id)
            if self._active(attempt, spec, binding):
                assert attempt.pane
                return LoginScreen(screen=self.terminal.screen(attempt.pane))
            assert attempt.result
            return attempt.result

    def send(self, runtime: str, account: str, attempt_id: str, code: str) -> None:
        if not 0 < len(code) <= MAX_LOGIN_INPUT or not code.isprintable():
            raise Invalid(f"expected a single line of up to {MAX_LOGIN_INPUT} characters")
        spec, binding = self._resolve(runtime, account)
        with self._account_lock(account):
            attempt = self._attempt(account, attempt_id)
            if not self._active(attempt, spec, binding):
                raise Conflict("the login command has ended")
            assert attempt.pane
            self.terminal.send(attempt.pane, code)

    def reap(self) -> None:
        with self._lock:
            running = [(account, a) for account, a in self._attempts.items() if a.result is None]
        for account, attempt in running:
            # Each attempt on its own: one that fails must not leave the others running past their timeout.
            with self._account_lock(account):
                self._reap(account, attempt)

    def _reap(self, account: str, attempt: Attempt) -> None:
        try:
            entry = self.accounts.entries.get(account)
            try:
                if entry is None:
                    raise Conflict("the account left the config")
                spec, binding = self._resolve(entry.runtime, account)
            except (NotFound, Conflict):
                self._finish(attempt, LoginStatus.UNREADABLE)
            else:
                self._active(attempt, spec, binding)
        except Unavailable as exc:
            logger.warning("account login cleanup will retry: %s", exc)
        except Exception as exc:  # noqa: BLE001 - logged by type only: its text may quote the pane
            logger.error("account login check failed (%s); its terminal is closed", type(exc).__name__)
            try:
                self._finish(attempt, LoginStatus.UNREADABLE)
            except Exception as again:  # noqa: BLE001
                logger.error("account login cleanup failed (%s)", type(again).__name__)

    async def run_loop(self) -> None:
        while True:
            await asyncio.sleep(1)
            try:
                await asyncio.to_thread(self.reap)
            except Exception:
                # The next pass retries: without this loop no timeout or exit is reaped till a restart.
                logger.exception("account login reaping failed")

    def close(self) -> None:
        with self._lock:
            self._closed = True
            attempts = list(self._attempts.items())
        for account, attempt in attempts:
            with self._account_lock(account):
                if attempt.result is None:
                    try:
                        self.terminal.stop(attempt.socket, attempt.pane)
                    except Unavailable as exc:
                        logger.warning("account login cleanup failed: %s", exc)
        with self._lock:
            self._attempts.clear()
            self._previous.clear()
        try:
            self.terminal.clear(self.sockets)  # one a stop above could not end
        except Unavailable as exc:
            logger.warning("account login cleanup failed: %s", exc)
