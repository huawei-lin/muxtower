"""The logins plan usage reads (`PlanSource`): each provider's Default and each configured account, and what one
poll of a login does when it cannot be read (`Keep`), never with the token in a log line."""

import logging
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TypeVar

from muxtower.errors import Unavailable
from muxtower.subscriptions.credentials import Unreadable
from muxtower.subscriptions.models import LoginState, PlanReport, Provider
from muxtower.subscriptions.ports import Secret
from muxtower.subscriptions.provider_client import redact

logger = logging.getLogger("muxtower.plan_usage")


@dataclass(frozen=True)
class PlanSource:
    """A login whose plan is read: a provider's Default (`account_id` None, the CLI's own folder), or a
    configured account (`[[accounts]]`) read from its own folder."""

    provider: Provider
    account_id: str | None = None
    label: str | None = None
    runtime: str | None = None
    root: Path | None = None

    @property
    def key(self) -> tuple[Provider, str]:
        return self.provider, self.account_id or ""

    @property
    def name(self) -> str:
        """For a log line: the provider, and the configured account's id (the owner's config, no secret)."""
        return f"{self.provider} ({self.account_id})" if self.account_id else str(self.provider)


DEFAULTS = (PlanSource(Provider.CLAUDE), PlanSource(Provider.CODEX))


class Keep(Exception):
    """Keep the last reading of this login (or, `drop`, let it go), with the state a configured account is in."""

    def __init__(self, state: LoginState | None = None, drop: bool = False) -> None:
        super().__init__()
        self.state = state
        self.drop = drop


def who(report: PlanReport, source: PlanSource) -> PlanReport:
    """The report, saying which login read it."""
    return report.model_copy(
        update={"account_id": source.account_id, "account_label": source.label, "runtime": source.runtime}
    )


def missing(source: PlanSource) -> None:
    """Not signed in: a Default login is left out; a configured account says so."""
    if source.account_id:
        raise Keep(LoginState.MISSING, drop=True)


# Not `def read_login[L]`: that syntax is 3.12's, and requires-python allows 3.11 (CI's daemon job runs it).
L = TypeVar("L")


def read_login(read: Callable[[Path | None], L], source: PlanSource) -> L:
    try:
        return read(source.root)
    except Unreadable as exc:
        if not source.account_id:  # a configured account's is logged once, as its state changes (`_note`)
            logger.info("plan usage: %s's sign-in is unreadable now (%s); kept the last reading", source.name, exc)
        raise Keep(LoginState.UNREADABLE) from None


def ask(token: Secret, source: PlanSource, *asks: Callable[[Secret], object]) -> list[object]:
    answers = []
    for ask in asks:
        try:
            answers.append(ask(token))
        except Unavailable as exc:
            logger.info("plan usage: %s: %s; kept the last reading", source.name, redact(str(exc), token))
            raise Keep() from None
        except Exception as exc:  # noqa: BLE001 - never the traceback: its text may carry what was sent
            logger.warning("plan usage: %s failed: %s", source.name, redact(f"{type(exc).__name__}: {exc}", token))
            raise Keep() from None
    return answers
