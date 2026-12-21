"""Todo items muxtower itself keeps up to date: a security incident's (`security/notices.py`), one item per
incident, its text and `security` rewritten in place while the incident lasts. The owner dismisses it by marking it
done or deleting it; muxtower never opens it again."""

import logging
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime

from pydantic import ValidationError

from muxtower.errors import NotFound
from muxtower.inbox.models import InboxStatus
from muxtower.inbox.store import InboxStore, Row
from muxtower.infra.audit import AuditLog
from muxtower.security.models import IncidentSummary

logger = logging.getLogger("muxtower")
ACTOR = "muxtower"


def summary_of(row: Row) -> IncidentSummary | None:
    if row.security_json is None:
        return None
    try:
        return IncidentSummary.model_validate_json(row.security_json)
    except ValidationError:  # written by another version: the item is shown without it
        logger.warning("Todo item %s: its security incident could not be read", row.id)
        return None


class SystemItems:
    def __init__(self, store: InboxStore, audit: AuditLog, changed: Callable[[], None]) -> None:
        self.store = store
        self.audit = audit
        self.changed = changed  # the Inbox's own: wakes its schedule, tells the app

    def add(self, text: str, summary: IncidentSummary) -> int:
        now = datetime.now(UTC)
        row = Row(0, text, None, InboxStatus.OPEN, now, now, None, 0, 1, security_json=summary.model_dump_json())
        row = self.store.add(row)
        self.audit.record(ACTOR, "inbox-add", None, f"item {row.id}")
        self.changed()
        return row.id

    def update(self, item_id: int, text: str, summary: IncidentSummary) -> bool:
        """Rewrites it in place; False when the owner dismissed it (done, or deleted). Reordered or edited by the
        owner, it is written all the same: only done or deleted stops it."""
        for _ in range(2):  # once more when it changed between the read and the write
            try:
                row = self.store.get(item_id)
            except NotFound:
                return False
            if row.status is InboxStatus.DONE:
                return False
            changed = replace(row, text=text, security_json=summary.model_dump_json(), updated_at=datetime.now(UTC))
            try:
                written = self.store.write(changed, row.version)
            except NotFound:
                return False
            if written is not None:
                self.changed()
                return True
        return True  # changed twice under it: the next write tries again
