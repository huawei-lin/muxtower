"""Incidents stored, audited and told: one Todo item rewritten in place, one push at open and at each step, never
twice across restarts (made-up addresses and names)."""

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from muxtower.inbox.models import InboxStatus
from muxtower.inbox.store import InboxStore, Row
from muxtower.inbox.system import SystemItems, summary_of
from muxtower.infra.audit import AuditLog
from muxtower.infra.db import Database
from muxtower.notify import notices
from muxtower.security.models import AddressKind, FailureKind, IncidentState
from muxtower.security.notices import IncidentNotices
from muxtower.security.service import IncidentService
from muxtower.security.store import IncidentStore
from muxtower.security.tracker import Address, Tracker

T0 = datetime(2026, 3, 1, 12, 0, tzinfo=UTC)
A = Address("203.0.113.7", AddressKind.INTERNET)
B = Address("198.51.100.20", AddressKind.INTERNET, via_proxy=True)


@dataclass
class Clock:
    now: datetime = T0

    def __call__(self) -> datetime:
        return self.now

    def at(self, seconds: float) -> datetime:
        self.now = T0 + timedelta(seconds=seconds)
        return self.now


@dataclass
class World:
    db: Database
    clock: Clock
    inbox: InboxStore
    audit: AuditLog
    store: IncidentStore
    pushes: list[tuple[str, str, int]] = field(default_factory=list)
    service: IncidentService | None = None

    def build(self, tracker: Tracker | None = None) -> IncidentService:
        notices_ = IncidentNotices(
            self.store, SystemItems(self.inbox, self.audit, lambda: None), self.push, "build-box", self.clock
        )
        service = IncidentService(self.store, self.audit, tracker or Tracker(), self.clock)
        service.tell_owner = lambda: notices_.tell
        self.service = service
        return service

    def push(self, title: str, body: str, item: int) -> int:
        self.pushes.append((title, body, item))
        return 1

    def fail(self, n: int, start: float, every: float = 1.0, address: Address = A) -> None:
        assert self.service is not None
        for i in range(n):
            self.service.tracker.failed(FailureKind.DEVICE_TOKEN, address, self.clock.at(start + i * every))

    def items(self) -> list[str]:
        rows, done = self.inbox.listed(True)
        return [r.text for r in rows + done]

    def actions(self) -> list[str]:
        with self.db.connect() as conn:
            return [r["action"] for r in conn.execute("SELECT action FROM audit_log ORDER BY id")]


@pytest.fixture
def world(tmp_path: Path) -> World:
    db = Database(tmp_path / "state" / "muxtower.db")
    db.migrate()
    return World(db, Clock(), InboxStore(db), AuditLog(db), IncidentStore(db))


def test_from_an_empty_store_it_opens_steps_and_closes(world: World) -> None:
    """The whole schedule, nothing seeded (daemon/AGENTS.md: a scheduled check is tested from an empty store)."""
    service = world.build()
    service.start()
    world.fail(10, 0)
    service.act()
    assert world.actions() == ["security-incident-open", "inbox-add"]
    assert len(world.pushes) == 1 and world.pushes[0][0] == "Failed sign-ins on build-box"
    assert world.pushes[0][1] == "10 failed attempts within 10 minutes from 1 address. muxtower blocks nothing."
    item = world.pushes[0][2]
    world.fail(90, 10, every=0.5, address=B)
    service.act()
    assert len(world.pushes) == 2 and world.pushes[1][1] == "Now 100 failed attempts from 2 addresses."
    assert world.pushes[1][2] == item
    world.fail(1, 100)
    service.act()  # within a minute of the last write: nothing written
    assert world.inbox.get(item).text.startswith("Failed sign-ins on build-box: 100 attempts in the last hour")
    world.clock.at(200)
    service.act()  # a minute on: written in place
    row = world.inbox.get(item)
    assert "101 attempts in the last hour" in row.text and len(world.items()) == 1
    summary = summary_of(row)
    assert summary is not None and summary.attempts == 101 and summary.state is IncidentState.OPEN
    assert [a.address for a in summary.addresses] == ["198.51.100.20", "203.0.113.7"]
    world.clock.at(100 + 3600)
    service.act()
    closed = world.inbox.get(item)
    assert closed.text == (
        "Ended: failed sign-ins on build-box: 101 attempts from 2 addresses over 2 min; at most 101 in 10 minutes."
    )
    assert closed.status is InboxStatus.OPEN  # left for the owner to dismiss
    assert world.actions()[-1] == "security-incident-close" and len(world.pushes) == 2
    assert world.actions().count("security-incident-step") == 1
    stored = world.store.get(1)
    assert stored is not None and stored.closed_at == T0 + timedelta(seconds=100 + 3600)


def test_a_flood_costs_no_write_per_failure(world: World) -> None:
    service = world.build()
    world.fail(10, 0)
    service.act()
    writes = []
    original = world.store.write
    world.store.write = lambda incident: writes.append(incident.attempts) or original(incident)  # type: ignore[method-assign]
    world.fail(50, 10, every=0.1)
    for second in range(15, 60):
        world.clock.at(second)
        service.act()
    assert writes == []  # 60 failures, no step, under a minute: nothing written
    world.clock.at(75)
    service.act()
    assert writes == [60]


def test_dismissed_mid_incident_stays_dismissed_but_a_step_still_pushes(world: World) -> None:
    service = world.build()
    world.fail(10, 0)
    service.act()
    item = world.pushes[0][2]
    row = world.inbox.get(item)
    from dataclasses import replace

    world.inbox.write(replace(row, status=InboxStatus.DONE, done_at=datetime.now(UTC)), row.version)
    world.fail(990, 10, every=0.1)
    world.clock.at(200)
    service.act()
    assert [p[1] for p in world.pushes][1:] == ["Now 1,000 failed attempts from 1 address."]
    assert world.inbox.get(item).status is InboxStatus.DONE
    rows, _ = world.inbox.listed(False)
    assert rows == []  # no new item for the same incident
    world.clock.at(200 + 3600)
    service.act()
    assert world.inbox.get(item).status is InboxStatus.DONE
    world.fail(10, 9000)
    service.act()
    rows, _ = world.inbox.listed(False)
    assert len(rows) == 1  # a later incident: a new item


def test_deleted_mid_incident_is_dismissed_too(world: World) -> None:
    service = world.build()
    world.fail(10, 0)
    service.act()
    world.inbox.delete(world.pushes[0][2])
    world.clock.at(100)
    world.fail(5, 100)
    world.clock.at(200)
    service.act()
    rows, _ = world.inbox.listed(False)
    assert rows == []


def test_a_restart_within_the_hour_resumes_without_a_push(world: World) -> None:
    service = world.build()
    world.fail(40, 0)
    service.act()
    service.flush()
    item = world.pushes[0][2]
    again = world.build()
    world.clock.at(1800)
    again.start()
    assert len(world.pushes) == 1
    world.fail(5, 1800)
    world.clock.at(1900)
    again.act()
    rows, _ = world.inbox.listed(False)
    assert [r.id for r in rows] == [item] and "45 since it began" in rows[0].text
    world.fail(55, 1900)
    again.act()
    assert len(world.pushes) == 2  # 100: the step, once


def test_a_restart_after_the_hour_closes_it_where_it_would_have_ended(world: World) -> None:
    service = world.build()
    world.fail(10, 0)
    service.act()
    again = world.build()
    world.clock.at(9 * 3600)
    again.start()
    stored = world.store.get(1)
    assert stored is not None and stored.state is IncidentState.CLOSED
    assert stored.closed_at == T0 + timedelta(seconds=9 + 3600)
    assert world.actions()[-1] == "security-incident-close" and len(world.pushes) == 1
    assert world.items()[0].startswith("Ended:")


def test_a_node_incident_is_told_once_per_step_and_reconnects_push_nothing(world: World) -> None:
    told = IncidentNotices(world.store, SystemItems(world.inbox, world.audit, lambda: None), world.push, "hub-box")
    node = Tracker()
    for i in range(10):
        node.failed(FailureKind.PAIR_CODE, A, world.clock.at(i))
    summary = node.snapshot(world.clock()).model_copy(update={"incident_id": 3, "daemon": "build-box"})  # type: ignore[union-attr]
    told.tell(summary)
    told.tell(summary)  # the same event again: a reconnect
    assert len(world.pushes) == 1 and world.pushes[0][0] == "Failed sign-ins on build-box"
    own = summary.model_copy(update={"daemon": None})  # the hub's own incident 3 is another one
    told.tell(own)
    assert len(world.pushes) == 2 and world.pushes[1][0] == "Failed sign-ins on hub-box"
    assert len(world.items()) == 2


def test_a_node_incident_that_ended_while_away_makes_its_item_without_a_push(world: World) -> None:
    told = IncidentNotices(world.store, SystemItems(world.inbox, world.audit, lambda: None), world.push, "hub-box")
    node = Tracker()
    for i in range(10):
        node.failed(FailureKind.DEVICE_TOKEN, A, world.clock.at(i))
    ended = node.tick(world.clock.at(9 + 3600))[0].model_copy(update={"incident_id": 8, "daemon": "build-box"})
    told.tell(ended)
    assert world.pushes == [] and world.items()[0].startswith("Ended: failed sign-ins on build-box")


def test_an_incident_item_push_is_settled_only_once_done_or_ended_and_old(world: World) -> None:
    service = world.build()
    world.fail(10, 0)
    service.act()
    item = world.pushes[0][2]
    shown = world.clock().timestamp()
    now = [shown + 60]
    settled = notices.inbox(world.inbox.get, lambda: now[0])
    world.fail(30, 100)
    world.clock.at(200)
    service.act()  # rewritten in place: still shown
    assert not settled(str(item), shown)
    world.clock.at(130 + 3600)
    service.act()  # ended
    assert not settled(str(item), shown)
    now[0] = shown + 12 * 3600
    assert settled(str(item), shown)


def test_incidents_closed_long_ago_are_pruned(world: World) -> None:
    service = world.build()
    world.fail(10, 0)
    service.act()
    world.clock.at(4000)
    service.act()
    assert world.store.get(1) is not None
    world.clock.at(91 * 86400)
    service.act()
    assert world.store.get(1) is None


def test_the_todo_item_carries_the_top_eight_addresses_and_the_history_all(world: World) -> None:
    service = world.build()
    for i in range(12):
        world.fail(i + 1, i * 10, every=0.1, address=Address(f"198.51.100.{i}", AddressKind.INTERNET))
    service.act()
    rows, _ = world.inbox.listed(False)
    summary = summary_of(rows[0])
    assert summary is not None and len(summary.addresses) == 8 and summary.addresses_distinct == 12
    assert summary.addresses[0].address == "198.51.100.11" and summary.addresses[0].attempts == 12
    stored = world.store.get(1)
    assert stored is not None and len(stored.addresses) == 12


def test_an_unreadable_incident_on_an_item_never_breaks_settling(world: World) -> None:
    """Junk in `security_json` (another version's): that item's push stays; the others settle as before."""
    now = datetime.now(UTC)
    junk = world.inbox.add(Row(0, "junk", None, InboxStatus.OPEN, now, now, None, 0, 1, security_json='{"nope": 1'))
    done = world.inbox.add(Row(0, "plain", None, InboxStatus.DONE, now, now, now, 0, 1))
    reminded = world.inbox.add(Row(0, "due", None, InboxStatus.OPEN, now, now, None, 0, 1, due_fired_at=now))
    settled = notices.inbox(world.inbox.get)
    shown = now.timestamp() + 1
    assert settled(str(junk.id), shown) is False
    assert settled(str(done.id), shown) is True
    assert settled(str(reminded.id), shown) is False
    assert settled(str(reminded.id), now.timestamp() - 1) is True  # written after it was shown
