"""When each of the daemon's own notices is settled (`notify/notices.py`)."""

from dataclasses import dataclass
from datetime import UTC, datetime

from muxtower.errors import NotFound
from muxtower.notify import notices

SHOWN = datetime(2026, 12, 1, 12, tzinfo=UTC).timestamp()


@dataclass
class Item:
    status: str = "open"
    updated_at: datetime = datetime(2026, 12, 1, 11, tzinfo=UTC)
    due_fired_at: datetime | None = datetime(2026, 12, 1, 12, tzinfo=UTC)
    security_json: str | None = None


@dataclass
class Trigger:
    enabled: bool = True


def test_login_plan_usage_and_recovery_settle_when_their_trouble_is_over() -> None:
    expired = [True]
    assert not notices.login(lambda: expired[0])("", SHOWN)
    expired[0] = False
    assert notices.login(lambda: expired[0])("", SHOWN)
    assert not notices.plan_usage(lambda _: True)("", SHOWN) and notices.plan_usage(lambda _: False)("", SHOWN)
    assert not notices.recovery(lambda: 2)("", SHOWN) and notices.recovery(lambda: 0)("", SHOWN)


def test_an_inbox_notice_settles_once_its_item_is_handled() -> None:
    items: dict[int, Item] = {7: Item()}

    def get(item_id: int) -> Item:
        if item_id not in items:
            raise NotFound("no item")
        return items[item_id]

    settled = notices.inbox(get)
    assert not settled("7", SHOWN)  # due, open, untouched since
    items[7] = Item(status="done")
    assert settled("7", SHOWN)
    items[7] = Item(due_fired_at=None)  # its due date changed or removed
    assert settled("7", SHOWN)
    items[7] = Item(updated_at=datetime(2026, 12, 1, 13, tzinfo=UTC))  # the owner changed it since
    assert settled("7", SHOWN)
    assert settled("8", SHOWN)  # deleted
    assert settled("not-a-number", SHOWN)


def test_a_trigger_notice_settles_when_the_trigger_is_gone_or_paused_or_its_news_is_old() -> None:
    triggers = {"deal-watch": Trigger()}

    def by_name(name: str) -> Trigger:
        if name not in triggers:
            raise NotFound("no trigger")
        return triggers[name]

    now = [SHOWN + 60]
    settled = notices.trigger(by_name, lambda: now[0])
    assert not settled("deal-watch", SHOWN)
    assert settled("renamed", SHOWN)
    triggers["deal-watch"] = Trigger(enabled=False)
    assert settled("deal-watch", SHOWN)
    triggers["deal-watch"] = Trigger()
    now[0] = SHOWN + notices.TRIGGER_NEWS_SECONDS
    assert settled("deal-watch", SHOWN)


def test_an_inbox_lookup_that_fails_is_not_taken_for_settled() -> None:
    import pytest

    def broken(_item_id: int) -> Item:
        raise ValueError("a row this hub cannot read")

    with pytest.raises(ValueError):  # PushService._is_settled counts a raise as not settled
        notices.inbox(broken)("7", SHOWN)


def test_informational_notices_expire_within_short_bounds() -> None:
    assert notices.TRIGGER_NEWS_SECONDS == 2 * 3600
    assert notices.INFO_NEWS_SECONDS == 3600
    now = [SHOWN + notices.INFO_NEWS_SECONDS - 1]
    ended = notices.ended(lambda: now[0])
    fresh = notices.fresh_start(lambda _: True, lambda: now[0])
    assert not ended("s1", SHOWN) and not fresh("s1", SHOWN)
    now[0] = SHOWN + notices.INFO_NEWS_SECONDS
    assert ended("s1", SHOWN) and fresh("s1", SHOWN)
