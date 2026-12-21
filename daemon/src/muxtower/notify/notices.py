"""When each of the daemon's own notices is settled (`PushService.notices`), so a push can name it for its
notification to go, as a session's goes once it is seen or answered.

- login: the Claude login works again (Remote Control polls without the expired error).
- plan_usage:<provider>:<key>: that account is no longer limited: its reset time has passed, or its usage, read
  again, shows the limit lifted. Each account has its own notification. `plan_usage` alone, the tag an older
  app shows every account's under, goes once no account is limited (`PushService.notify_plan` keeps both).
- recovery: no session here waits to be started again: each interrupted one was recovered or archived.
- inbox: the item is handled: done, deleted, its due date changed or removed, or the item changed after the
  notification came (any write of it, the owner's or the hub's). A security incident's item (`security/`), which
  muxtower rewrites in place while the incident lasts, is settled only once it is done or deleted, or its incident
  has ended and the notification is TRIGGER_NEWS_SECONDS old.
- trigger: the trigger is gone or paused, or its news is TRIGGER_NEWS_SECONDS old: a trigger's push is news
  of an event, never a question, and no later state says the owner saw it.
- trigger_approval: the agent's trigger it asks about is approved or rejected, or gone (deleted or renamed).
- fresh_start:<session>: TRIGGER_NEWS_SECONDS old, or the session is gone: news of a fresh start that failed.
- ended:<session>: TRIGGER_NEWS_SECONDS old: news of a session that ended on its own (`notify/ended.py`).
- team_trust:<session>: the same: news that muxtower trusted a folder of the team's repository for the owner.

Each check is blocking (a database read at most) and runs in the push dispatcher's thread; one that
raises counts as not settled (`PushService._is_settled`)."""

import time
from collections.abc import Callable
from datetime import datetime
from typing import Protocol

from pydantic import ValidationError

from muxtower.errors import NotFound
from muxtower.notify.service import NoticeSettled
from muxtower.security.models import IncidentState, IncidentSummary

TRIGGER_NEWS_SECONDS = 2 * 3600
INFO_NEWS_SECONDS = 3600


class InboxRow(Protocol):
    @property
    def status(self) -> str: ...
    @property
    def updated_at(self) -> datetime: ...
    @property
    def due_fired_at(self) -> datetime | None: ...
    @property
    def security_json(self) -> str | None: ...


class ApprovalLike(Protocol):
    @property
    def state(self) -> str: ...


class TriggerLike(Protocol):
    @property
    def enabled(self) -> bool: ...
    @property
    def approval(self) -> ApprovalLike: ...


def login(expired: Callable[[], bool]) -> NoticeSettled:
    return lambda _about, _at: not expired()


def plan_usage(limited: Callable[[str], bool]) -> NoticeSettled:
    """`limited(about)`: whether that account (`<provider>:<key>`) is limited; "" any account."""
    return lambda about, _at: not limited(about)


def recovery(waiting: Callable[[], int]) -> NoticeSettled:
    return lambda _about, _at: waiting() == 0


def inbox(item: Callable[[int], InboxRow], clock: Callable[[], float] = time.time) -> NoticeSettled:
    """`item` raises NotFound for an item deleted."""

    def settled(about: str, shown_at: float) -> bool:
        try:
            item_id = int(about)
        except ValueError:
            return True  # not an item's key: nothing to keep it for
        try:
            row = item(item_id)
        except NotFound:
            return True
        if row.status == "done":
            return True
        if row.security_json is not None:  # rewritten in place: its writes settle nothing
            try:
                incident = IncidentSummary.model_validate_json(row.security_json)
            except ValidationError:  # written by another version: kept, never raised into the push dispatcher
                return False
            return incident.state is IncidentState.CLOSED and clock() - shown_at >= TRIGGER_NEWS_SECONDS
        return row.due_fired_at is None or row.updated_at.timestamp() > shown_at

    return settled


def trigger(by_name: Callable[[str], TriggerLike], clock: Callable[[], float] = time.time) -> NoticeSettled:
    """`by_name` raises NotFound for a trigger deleted (or renamed)."""

    def settled(about: str, shown_at: float) -> bool:
        if clock() - shown_at >= TRIGGER_NEWS_SECONDS:
            return True
        try:
            return not by_name(about).enabled
        except NotFound:
            return True

    return settled


def trigger_approval(by_name: Callable[[str], TriggerLike]) -> NoticeSettled:
    """`by_name` raises NotFound for a trigger deleted (or renamed). A question: kept until answered."""

    def settled(about: str, _shown_at: float) -> bool:
        try:
            return by_name(about).approval.state != "pending"
        except NotFound:
            return True

    return settled


def ended(clock: Callable[[], float] = time.time) -> NoticeSettled:
    """News of a session gone already: settled once old."""
    return lambda _about, shown_at: clock() - shown_at >= INFO_NEWS_SECONDS


def fresh_start(exists: Callable[[str], bool], clock: Callable[[], float] = time.time) -> NoticeSettled:
    """`exists`: whether the session is still known. News: no later state says the owner saw it."""

    def settled(about: str, shown_at: float) -> bool:
        return clock() - shown_at >= INFO_NEWS_SECONDS or not exists(about)

    return settled
