"""`concierge.enabled`'s default, and why an upgrade never starts a concierge (PM decision A).

A fresh install takes the computed default: on, on a hub where a runtime that can host the concierge is installed
and signed in (`app.py` concierge_default). An upgraded hub where nothing set it gets it set off, once, as the
database migrates to `VERSION` (`upgrade_default`): stored as `false` by `UPGRADE`, or, where the config file (or
the environment) sets it, as the file's value by `UPGRADE_FILE`, so that deleting that line later never turns it on.
Only an `UPGRADE` false is offered to the owner (`offered`), once: either answer is theirs, and no longer offered."""

import json
import sqlite3
from collections.abc import Callable
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from muxtower.config import Settings

if TYPE_CHECKING:
    from muxtower.settings.service import SettingsService

KEY = "concierge.enabled"
VERSION = "060_concierge_default"  # its marker migration
UPGRADE = "upgrade"  # who stored false on an upgrade where nothing set it
UPGRADE_FILE = "upgrade-file"  # who stored the file's value on an upgrade where the file sets it


def upgrade_default(settings: Settings) -> Callable[[sqlite3.Connection, bool], None]:
    """Run once, as `VERSION` is applied (`Database.migrate` after), on its connection: on an upgrade (not
    `fresh`) with no stored value, the value stored, and an audit row. A fresh install: nothing."""

    def apply(conn: sqlite3.Connection, fresh: bool) -> None:
        if fresh or conn.execute("SELECT 1 FROM settings_values WHERE key = ?", (KEY,)).fetchone():
            return
        by_file = KEY in settings.set_by_file
        value, by = (settings.concierge.enabled, UPGRADE_FILE) if by_file else (False, UPGRADE)
        now = datetime.now(UTC).isoformat()
        conn.execute(
            "INSERT INTO settings_values (key, value, updated_at, updated_by) VALUES (?, ?, ?, ?)",
            (KEY, json.dumps(value), now, by),
        )
        conn.execute(
            "INSERT INTO audit_log (at, actor, action, session_id, detail) VALUES (?, ?, ?, ?, ?)",
            (now, by, "settings", None, f"{KEY}={json.dumps(value)}"),
        )

    return apply


def offered(service: "SettingsService", can_run: Callable[[], bool]) -> bool:
    """Whether the app offers to turn it on (`SettingView.offer`): it was set off by an upgrade and no one since
    (not the file, not the owner), and here it could run (`can_run`: a hub with a signed-in runtime that hosts it)."""
    given, value, by = service.explicit(KEY)
    return given and by == UPGRADE and value is False and can_run()
