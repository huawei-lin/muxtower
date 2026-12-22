"""The security slice of the audit log: only the actions `SecurityAction` lists (exact names, and `asked <what>`),
newest first, paged by id. An action that only looks like one (`asked-x`, `allowedX`) is never served."""

import json
import re
from datetime import datetime

from muxtower.infra.db import Database
from muxtower.security.models import (
    ASKED_PREFIX,
    EXACT_ACTIONS,
    SecurityAction,
    SecurityEvent,
)

INCIDENT_ACTIONS = {SecurityAction.INCIDENT_OPEN, SecurityAction.INCIDENT_STEP, SecurityAction.INCIDENT_CLOSE}
# The security rows of `audit_log`, in SQL, with its parameters: what is served here and kept longer (`retention.py`).
SECURITY_ROW = "(action IN (SELECT value FROM json_each(?)) OR (substr(action, 1, ?) = ? AND length(action) > ?))"
SECURITY_ROW_ARGS = (json.dumps(sorted(EXACT_ACTIONS)), len(ASKED_PREFIX), ASKED_PREFIX, len(ASKED_PREFIX))
_INCIDENT = re.compile(r"incident (\d{1,18}):")  # linear: no nesting, bounded digits


def event_of(row_id: int, at: str, actor: str, action: str, detail: str | None) -> SecurityEvent | None:
    """The row as a security event, or None when its action is not one."""
    asked = None
    if action in EXACT_ACTIONS:
        kind = SecurityAction(action)
    elif action.startswith(ASKED_PREFIX) and len(action) > len(ASKED_PREFIX):
        kind, asked = SecurityAction.ASKED, action[len(ASKED_PREFIX) :]
    else:
        return None
    incident_id = None
    if kind in INCIDENT_ACTIONS and detail and (found := _INCIDENT.match(detail)):
        incident_id = int(found.group(1))
    return SecurityEvent(
        id=row_id, at=datetime.fromisoformat(at), actor=actor, action=kind, asked=asked, detail=detail,
        incident_id=incident_id,
    )  # fmt: skip


class SecurityEventLog:
    def __init__(self, db: Database) -> None:
        self.db = db

    def page(self, before: int | None, limit: int) -> tuple[list[SecurityEvent], int | None]:
        """Newest first, ids below `before`; and the `before` of the next page, if there is one."""
        with self.db.connect() as conn:
            rows = conn.execute(
                f"SELECT id, at, actor, action, detail FROM audit_log WHERE id < ? AND {SECURITY_ROW}"  # noqa: S608 - constant
                " ORDER BY id DESC LIMIT ?",
                (before if before is not None else 2**62, *SECURITY_ROW_ARGS, limit + 1),
            ).fetchall()
        found: list[SecurityEvent] = []
        for row in rows[:limit]:
            event = event_of(row["id"], row["at"], row["actor"], row["action"], row["detail"])
            if event is not None:  # checked again here: SQL picked them, the model decides
                found.append(event)
        return found, (rows[limit - 1]["id"] if len(rows) > limit else None)
