"""How long the audit log is kept: by age and rows, its security history apart, off the event loop (made-up rows)."""

import asyncio
import logging
import sqlite3
import time
from collections import Counter
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from pydantic import ValidationError

from muxtower.config import AuditSettings, load_settings
from muxtower.infra.audit import AuditLog
from muxtower.infra.db import Database
from muxtower.security import retention
from muxtower.security.events import SECURITY_ROW, SECURITY_ROW_ARGS, SecurityEventLog
from muxtower.security.models import KEPT_DAYS, SecurityAction
from muxtower.security.retention import AuditRetention
from muxtower.settings.catalog import FIELDS

NOW = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)


@pytest.fixture
def db(tmp_path: Path) -> Database:
    db = Database(tmp_path / "state" / "muxtower.db")
    db.migrate()
    return db


def _add(db: Database, action: str, days_ago: float, n: int = 1) -> None:
    at = (NOW - timedelta(days=days_ago)).isoformat()
    with db.connect() as conn:
        conn.executemany(
            "INSERT INTO audit_log (at, actor, action, session_id) VALUES (?, 'phone', ?, 's1')", [(at, action)] * n
        )


def _left(db: Database) -> Counter[str]:
    with db.connect() as conn:
        return Counter(r["action"] for r in conn.execute("SELECT action FROM audit_log"))


def _prune(db: Database, **limits: int) -> int:
    pruner = AuditRetention(db, lambda: AuditSettings(**limits), lambda: NOW)
    pruner._from = None  # its wait after a long silence has a test of its own
    return asyncio.run(pruner.prune())


def test_each_kind_of_row_goes_at_its_own_age(db: Database) -> None:
    for days in (400, 100, 80):
        _add(db, "input", days)
        _add(db, "revoke-device", days)
        _add(db, "asked pair-code", days)
        _add(db, "asked-x", days)  # looks like one: an ordinary row
    _add(db, "input", 0)
    assert _prune(db) == 6
    assert _left(db) == {"input": 2, "asked-x": 1, "revoke-device": 2, "asked pair-code": 2}


def test_a_flood_of_other_rows_never_pushes_out_the_security_history(db: Database) -> None:
    _add(db, "revoke-device", 200, 5)
    _add(db, "input", 10, 1500)
    assert _prune(db, keep_rows=1000) == 500
    assert _left(db) == {"input": 1000, "revoke-device": 5}


def test_the_security_history_has_a_bound_too_its_oldest_first(db: Database) -> None:
    _add(db, "denied", 103, 700)
    _add(db, "allowed", 102, 700)
    assert _prune(db, security_keep_rows=1000) == 400
    assert _left(db) == {"denied": 300, "allowed": 700}


def test_a_flood_of_fresh_pairing_codes_pushes_out_nothing_recent(
    db: Database, caplog: pytest.LogCaptureFixture
) -> None:
    _add(db, "revoke-device", 95)  # past the floor: the rows limit takes it
    _add(db, "revoke-device", 89, 3)
    _add(db, "pair-code", 0, 20_500)
    assert _prune(db) == 1
    assert _left(db) == {"revoke-device": 3, "pair-code": 20_500}
    assert [r.levelno for r in caplog.records if "over its rows limit" in r.message] == [logging.WARNING]


def test_a_flood_of_other_rows_leaves_a_teams_week_whole(db: Database, caplog: pytest.LogCaptureFixture) -> None:
    _add(db, "mcp:send_message", 9)
    _add(db, "mcp:send_message", 6.9, 3)
    _add(db, "mcp:read_session", 0, 1200)
    assert _prune(db, keep_rows=1000) == 1
    assert len(AuditLog(db).messages(NOW - timedelta(days=7))) == 3
    assert caplog.text.count("over its rows limit") == 1


def test_within_its_limits_nothing_is_said(db: Database, caplog: pytest.LogCaptureFixture) -> None:
    _add(db, "input", 1, 5)
    assert _prune(db) == 0 and not caplog.records


@pytest.mark.parametrize(
    ("action", "security"),
    [(a.value, True) for a in SecurityAction if a is not SecurityAction.ASKED]
    + [("asked x", True)]
    + [(a, False) for a in ("asked", "asked-x", "asked ", "allowedX", "input")],
)  # fmt: skip
def test_what_is_kept_longer_is_what_the_history_serves(db: Database, action: str, security: bool) -> None:
    _add(db, action, 100)
    with db.connect() as conn:
        row = conn.execute(f"SELECT {SECURITY_ROW} FROM audit_log", SECURITY_ROW_ARGS).fetchone()  # noqa: S608
    assert bool(row[0]) is security
    assert bool(SecurityEventLog(db).page(None, 5)[0]) is security
    _add(db, "input", 0)
    assert _prune(db) == (0 if security else 1)


def test_the_newest_pairing_is_beyond_the_rows_limit_too(db: Database) -> None:
    _add(db, "paired", 200)
    _add(db, "denied", 150, 1100)
    assert _prune(db, security_keep_rows=1000) == 100
    assert _left(db)["paired"] == 1


def test_the_newest_row_stays_even_when_it_is_asked_for(db: Database) -> None:
    _add(db, "input", 200, 3)
    pruner = AuditRetention(db, AuditSettings, lambda: NOW)
    with db.connect() as conn:
        ids = [r["id"] for r in conn.execute("SELECT id FROM audit_log")]
    assert pruner.delete(ids) == 2 and _left(db) == {"input": 1}


def test_after_a_long_silence_nothing_goes_for_a_day(db: Database, caplog: pytest.LogCaptureFixture) -> None:
    _add(db, "input", 95, 4)
    _add(db, "input", 31)
    up = 50.0
    pruner = AuditRetention(db, AuditSettings, lambda: NOW, lambda: up)
    _add(db, "input", 0)  # written since the start: says nothing of the clock
    assert "in case the clock is wrong" in caplog.text
    assert asyncio.run(pruner.prune()) == 0
    up += retention.SILENCE_WAIT_SECONDS - 1
    assert asyncio.run(pruner.prune()) == 0
    up += 1
    assert asyncio.run(pruner.prune()) == 4


def test_the_newest_pairing_and_the_newest_row_stay_whatever_their_age(db: Database) -> None:
    _add(db, "paired", 900, 2)  # what tells a daemon without its latch that a device was paired before
    _add(db, "input", 800, 3)
    assert _prune(db) == 3
    assert _left(db) == {"paired": 1, "input": 1}
    assert AuditLog(db).ever("paired")
    with db.connect() as conn:
        newest = conn.execute("SELECT MAX(id) FROM audit_log").fetchone()[0]
    _add(db, "input", 0)
    with db.connect() as conn:  # no id is given twice
        assert conn.execute("SELECT MAX(id) FROM audit_log").fetchone()[0] == newest + 1


def test_the_history_pages_on_over_what_was_deleted(db: Database) -> None:
    _add(db, "denied", 400, 4)
    _add(db, "allowed", 5, 4)
    log = SecurityEventLog(db)
    _, within_kept = log.page(None, 2)
    _, within_deleted = log.page(None, 6)
    assert within_kept is not None and within_deleted is not None
    assert _prune(db) == 4
    events, more = log.page(within_kept, 2)
    assert len(events) == 2 and more is None
    assert log.page(within_deleted, 2) == ([], None)


def test_a_teams_week_is_whole_at_the_shortest_setting(db: Database) -> None:
    _add(db, "mcp:send_message", 6.9, 3)
    _add(db, "input", 6.9, 2)
    _add(db, "input", 9)
    _add(db, "input", 0)
    since = NOW - timedelta(days=7)
    audit = AuditLog(db)
    before = (audit.messages(since), audit.owner_touches(since))
    assert _prune(db, keep_days=8) == 1
    assert (audit.messages(since), audit.owner_touches(since)) == before
    with pytest.raises(ValidationError):
        AuditSettings(keep_days=7)


def test_the_least_that_can_be_set_is_never_below_the_floors() -> None:
    AuditSettings(keep_days=retention.FLOOR_DAYS, security_keep_days=KEPT_DAYS)
    for bad in (
        {"keep_days": retention.FLOOR_DAYS - 1}, {"security_keep_days": KEPT_DAYS - 1},
        {"keep_days": 0}, {"security_keep_days": 0}, {"keep_rows": 0}, {"security_keep_rows": 0}, {"keep_rows": -1},
    ):  # fmt: skip
        with pytest.raises(ValidationError):
            AuditSettings.model_validate(bad)


@pytest.mark.parametrize(
    ("text", "kept"),
    [
        ("[audit]\nkeep_days = 0\nkeep_rows = 5000\n", {"keep_rows": 5000}),
        ('[audit]\nsecurity_keep_days = "a year"\nkeep_days = 30\n', {"keep_days": 30}),
        ("audit = 5\n", {}),
    ],
)
def test_a_bad_value_is_left_out_and_the_daemon_starts(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, text: str, kept: dict[str, int]
) -> None:
    file = tmp_path / "config.toml"
    file.write_text(text)
    assert load_settings(file, env={}).audit == AuditSettings(**kept)
    assert "ignoring audit" in caplog.text


def test_the_loop_answers_and_others_write_between_batches(db: Database, monkeypatch: pytest.MonkeyPatch) -> None:
    _add(db, "input", 100, 5 * retention.BATCH)
    _add(db, "input", 0)
    pruner = AuditRetention(db, AuditSettings, lambda: NOW)
    seen: list[int] = []
    delete, due = pruner.delete, pruner.due

    def slow_due() -> list[int]:
        time.sleep(0.2)
        return due()

    def slow_delete(ids: list[int]) -> int:
        seen.append(len(ids))
        time.sleep(0.05)
        return delete(ids)

    monkeypatch.setattr(pruner, "due", slow_due)
    monkeypatch.setattr(pruner, "delete", slow_delete)

    async def run() -> tuple[int, int]:
        pruning = asyncio.create_task(pruner.prune())
        ticks = written = 0
        while not pruning.done():
            await asyncio.sleep(0.01)
            ticks += 1
            if len(seen) in (2, 3):
                await asyncio.to_thread(_add, db, "approve", 0)
                written += 1
        assert await pruning == 5 * retention.BATCH
        return ticks, written

    ticks, written = asyncio.run(run())
    assert seen == [retention.BATCH] * 5
    assert ticks >= 10  # on the loop, the sleeps above would have left none
    assert written and _left(db) == {"input": 1, "approve": written}


def test_finding_what_is_due_does_not_wait_for_the_shared_connection(db: Database) -> None:
    _add(db, "input", 100, 3)
    _add(db, "input", 0)
    pruner = AuditRetention(db, AuditSettings, lambda: NOW)

    async def run() -> list[int]:
        with db.connect() as conn:  # held, with a write not committed yet
            conn.execute("INSERT INTO audit_log (at, actor, action) VALUES ('2020-01-01', 'phone', 'input')")
            return await asyncio.wait_for(asyncio.to_thread(pruner.due), 4)

    assert len(asyncio.run(run())) == 3


def test_a_round_that_fails_is_logged_and_the_next_comes(
    db: Database, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(retention, "FIRST_SECONDS", 0)
    monkeypatch.setattr(retention, "EVERY_SECONDS", 0)
    pruner = AuditRetention(db, AuditSettings, lambda: NOW)
    rounds = 0

    async def run() -> None:
        again = asyncio.Event()

        async def prune() -> int:
            nonlocal rounds
            rounds += 1
            if rounds == 1:
                raise sqlite3.OperationalError("disk is full")
            again.set()
            return 0

        monkeypatch.setattr(pruner, "prune", prune)
        task = asyncio.create_task(pruner.run_loop())
        await asyncio.wait_for(again.wait(), 5)
        task.cancel()

    asyncio.run(run())
    assert "could not be deleted" in caplog.text


def test_set_in_the_file_or_the_environment_only(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    file = tmp_path / "config.toml"
    file.write_text("[audit]\nkeep_days = 30\n\n[a_later_version]\nx = 1\n")  # a section unknown here is ignored
    monkeypatch.setenv("MUXTOWER_AUDIT_SECURITY_KEEP_DAYS", "700")
    settings = load_settings(file)
    assert (settings.audit.keep_days, settings.audit.security_keep_days) == (30, 700)
    assert not [f.key for f in FIELDS if f.key.startswith("audit")]
