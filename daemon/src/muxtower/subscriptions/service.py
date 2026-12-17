"""The hub's book of plans: each machine's newest reports, as accounts with the machines using them.

A machine's report replaces what it said before (an account it no longer reads is no longer its). An account
shows its newest report, limited while any machine says it is. When an account becomes limited the owner's
devices get one push (`announce`), not again while that limit lasts, however many machines say it; nothing
is pushed before (the app shows a window near its limit itself). Each account's push has its own notice
(`plan_usage:<provider>:<key>`), named once that account is no longer limited, and says which configured account
(`[[accounts]]`) it is when it is not a Default login.

An account is one per key, however many machines and configured accounts read it (one subscription signed in
on two machines, or as Default on one and as "work" on another). It is Default when any machine reads it with
its Default login (a report from an older node names no account: Default)."""

import asyncio
import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, tzinfo
from typing import Any

from pydantic import ValidationError

from muxtower.subscriptions.models import (
    PROVIDER_LABELS,
    MachineLogin,
    PlanAccount,
    PlanLogin,
    PlanMachine,
    PlanReport,
    PlanReports,
    Provider,
)
from muxtower.subscriptions.parse import account_key

logger = logging.getLogger("muxtower.plan_usage")


@dataclass(frozen=True)
class Limit:
    provider: Provider
    account: str
    until: datetime
    plan: str | None
    machines: tuple[str, ...]
    label: str | None = None  # a configured account's (not Default)

    @property
    def notice(self) -> str:
        """Its notice's key after `plan_usage:` (`notify/notices.py`)."""
        return notice_of(self.provider, self.account)


def notice_of(provider: Provider, account: str) -> str:
    return f"{provider}:{account}"


class PlanBook:
    def __init__(
        self, push: Callable[[str, str, str], object] | None = None, zone: Callable[[], tzinfo | None] = lambda: None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:  # fmt: skip
        self.push = push  # (title, body, the account's notice) to every device
        self.zone = zone  # the owner's time zone, for the push's "until 14:00"; None: this machine's
        self.clock = clock
        self._lock = threading.Lock()
        self._by_machine: dict[str, dict[tuple[Provider, str, str | None], PlanReport]] = {}
        self._logins: dict[str, list[PlanLogin]] = {}
        self._pushed: dict[tuple[Provider, str], datetime] = {}  # the limit each account was last pushed for

    def take(self, machine: str, reports: list[PlanReport], logins: list[PlanLogin] | None = None) -> list[Limit]:
        """A machine's reports and its configured accounts not read, whole; returns the limits newly reached
        (each to `announce` once)."""
        with self._lock:
            self._by_machine[machine] = {(r.provider, r.account, r.account_id): r for r in reports}
            if not reports:
                del self._by_machine[machine]
            self._logins[machine] = list(logins or [])
            if not logins:
                del self._logins[machine]
            return self._due()

    def heard(self, machine: str, data: Any) -> None:
        """A node's `plan_usage` event, on the event loop: kept, and a push sent beside it when one is due."""
        try:
            told = PlanReports.model_validate(data)
        except ValidationError:
            logger.info("plan usage: %s sent a report this hub cannot read", machine)
            return
        if due := self.take(machine, told.all_reports, told.logins):
            asyncio.get_running_loop().run_in_executor(None, self.announce, due)

    def forget(self, machine: str) -> None:
        with self._lock:
            self._by_machine.pop(machine, None)
            self._logins.pop(machine, None)

    def clear(self) -> None:
        with self._lock:
            self._by_machine.clear()
            self._logins.clear()

    def accounts(self) -> list[PlanAccount]:
        with self._lock:
            return _accounts(self._by_machine, self.clock())

    def logins(self) -> list[MachineLogin]:
        """Each machine's configured accounts not read now, and why."""
        with self._lock:
            logins = sorted(self._logins.items())
        return [
            MachineLogin(machine=machine, provider_label=PROVIDER_LABELS[login.provider], **login.model_dump())
            for machine, told in logins
            for login in told
        ]

    def limited(self, notice: str = "") -> bool:
        """Whether that account (its notice, `Limit.notice`) is limited now; "" (the notice of every account,
        as an older app shows it): any."""
        return any(
            a.limited_until is not None and (not notice or notice_of(a.provider, a.account) == notice)
            for a in self.accounts()
        )

    def _due(self) -> list[Limit]:
        """Under the lock: accounts limited now that were not already pushed for this limit."""
        now = self.clock()
        due = []
        for account in _accounts(self._by_machine, now):
            key, until = (account.provider, account.account), account.limited_until
            if until is None:
                continue
            pushed = self._pushed.get(key)
            if pushed is None or pushed <= now:  # none yet, or the last limit has passed: a new one
                machines = tuple(m.machine for m in account.machines)
                label = None if account.default else account.label
                due.append(Limit(account.provider, account.account, until, account.plan, machines, label))
                self._pushed[key] = until
            else:
                self._pushed[key] = max(until, pushed)  # the same limit, said again or longer
        return due

    def announce(self, due: list[Limit]) -> None:
        """Blocking: one push for each limit newly reached."""
        if self.push is None:
            return
        for limit in due:
            title, body = self.text(limit)
            try:
                self.push(title, body, limit.notice)
            except Exception:
                logger.exception("plan usage: the push for %s failed", limit.provider)

    def text(self, limit: Limit) -> tuple[str, str]:
        zone = self.zone()
        until, now = limit.until.astimezone(zone), self.clock().astimezone(zone)
        at = until.strftime("%H:%M") if until.date() == now.date() else until.strftime("%a %H:%M")
        plan = f"{limit.plan.capitalize()} plan" if limit.plan else "The plan"
        where = f", used on {', '.join(limit.machines)}" if limit.machines else ""
        family = PROVIDER_LABELS[limit.provider]
        name = f"{family} ({limit.label})" if limit.label else family
        return f"{name} limited until {at}", f"{plan}{where}: requests are refused until then."


def _accounts(
    by_machine: dict[str, dict[tuple[Provider, str, str | None], PlanReport]], now: datetime
) -> list[PlanAccount]:
    grouped: dict[tuple[Provider, str], list[tuple[str, PlanReport]]] = {}
    for machine, reports in by_machine.items():
        for (provider, account, _), report in reports.items():
            if provider is Provider.ANTIGRAVITY:
                # No stable subscription id in the native reply. Identical homes on two nodes are distinct.
                account = account_key(provider, f"{machine}:{account}")
            grouped.setdefault((provider, account), []).append((machine, report))
    accounts = []
    for (provider, account), seen in sorted(grouped.items()):
        newest = max((r for _, r in seen), key=lambda r: r.observed_at)
        limits = [r.limited_until for _, r in seen if r.limited_until is not None and r.limited_until > now]
        machines = sorted(seen, key=lambda s: s[1].observed_at, reverse=True)
        configured = [r for _, r in machines if r.account_id is not None]
        default = len(configured) < len(machines)
        accounts.append(PlanAccount(
            provider=provider, provider_label=PROVIDER_LABELS[provider], account=account, plan=newest.plan,
            windows=newest.windows,
            limited_until=max(limits, default=None), observed_at=newest.observed_at,
            machines=[
                PlanMachine(machine=m, reported_at=r.observed_at, account_id=r.account_id, account_label=_label(r))
                for m, r in machines
            ],
            default=default, label=None if default else _label(configured[0]),
        ))  # fmt: skip
    return accounts


def _label(report: PlanReport) -> str | None:
    return (report.account_label or report.account_id) if report.account_id else None
