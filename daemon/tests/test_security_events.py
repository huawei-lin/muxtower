"""The security slice of the audit log: listed actions only, exact names and `asked <what>`, paged."""

from pathlib import Path

import pytest

from muxtower.infra.audit import AuditLog
from muxtower.infra.db import Database
from muxtower.security.events import SecurityEventLog, event_of
from muxtower.security.models import SecurityAction


@pytest.fixture
def db(tmp_path: Path) -> Database:
    db = Database(tmp_path / "state" / "muxtower.db")
    db.migrate()
    return db


def test_only_security_actions_are_served(db: Database) -> None:
    audit = AuditLog(db)
    audit.record("phone", "input", "s1")
    audit.record("phone", "paired")
    audit.record("phone", "asked pair-code", detail="confirmation 4")
    audit.record("phone", "asked-x")  # look-alikes: never served
    audit.record("phone", "allowedX")
    audit.record("phone", "asked ")
    audit.record("phone", "Paired")
    audit.record("muxtower", "security-incident-open", detail="incident 7: 10 failed attempts within 10 minutes")
    audit.record("phone", "revoke-device", detail="old-tablet")
    events, more = SecurityEventLog(db).page(None, 50)
    assert more is None
    assert [(e.action, e.asked) for e in events] == [
        (SecurityAction.REVOKE_DEVICE, None),
        (SecurityAction.INCIDENT_OPEN, None),
        (SecurityAction.ASKED, "pair-code"),
        (SecurityAction.PAIRED, None),
    ]
    assert events[1].incident_id == 7 and events[1].actor == "muxtower"


def test_pages_by_id_newest_first(db: Database) -> None:
    audit = AuditLog(db)
    for i in range(7):
        audit.record(f"device-{i}", "paired")
        audit.record("phone", "input", "s1")
    log = SecurityEventLog(db)
    first, before = log.page(None, 3)
    assert [e.actor for e in first] == ["device-6", "device-5", "device-4"] and before is not None
    second, before = log.page(before, 3)
    assert [e.actor for e in second] == ["device-3", "device-2", "device-1"] and before is not None
    third, before = log.page(before, 3)
    assert [e.actor for e in third] == ["device-0"] and before is None


def test_an_incident_id_is_read_only_from_incident_actions() -> None:
    other = event_of(1, "2026-03-01T12:00:00+00:00", "phone", "paired", "incident 9: made up by a device name")
    assert other is not None and other.incident_id is None
    assert event_of(2, "2026-03-01T12:00:00+00:00", "phone", "pair-codes", None) is None
