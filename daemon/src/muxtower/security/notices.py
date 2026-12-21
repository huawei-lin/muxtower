"""Telling the owner of incidents: this daemon's own, and its nodes' (their `security` link event). One Todo item
per incident, rewritten in place; one push when it opens and one at each step (100, 1,000, …), never two for the
same step, across restarts and reconnects (`security_notices`). Kept where the owner's Todo is: on the hub, or a
daemon without one. Blocking: the database, run in a thread."""

import logging
from collections.abc import Callable
from datetime import UTC, datetime

from muxtower.inbox.system import SystemItems
from muxtower.security import text
from muxtower.security.models import IncidentState, IncidentSummary
from muxtower.security.store import OWN, IncidentStore, Notice
from muxtower.security.windows import step_of

logger = logging.getLogger("muxtower")


class IncidentNotices:
    def __init__(
        self, store: IncidentStore, items: SystemItems, push: Callable[[str, str, int], int], daemon_name: str,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:  # fmt: skip
        self.store = store
        self.items = items
        self.push = push  # (title, body, Todo item): to every device
        self.daemon_name = daemon_name
        self.clock = clock

    def tell(self, incident: IncidentSummary) -> None:
        """The incident as it is now (`daemon`: a node's, or None for this daemon's own)."""
        if not incident.incident_id:
            return  # not stored yet where it happened: told once it is
        key = incident.daemon or OWN
        name = incident.daemon or self.daemon_name
        body = text.item_text(name, incident)
        closed = incident.state is IncidentState.CLOSED
        step = step_of(incident.attempts)
        found = self.store.notice(key, incident.incident_id)
        if found is None:
            item = self.items.add(body, incident)
            if not closed:  # one that opened and ended while its node was away: its Todo item only
                self.push(text.push_title(name), text.push_body(incident, True), item)
            self.store.set_notice(Notice(key, incident.incident_id, item, step, False), self.clock())
            return
        dismissed = found.dismissed
        if not dismissed and found.inbox_item_id is not None:
            dismissed = not self.items.update(found.inbox_item_id, body, incident)
        pushed = found.pushed_step
        if not closed and step > pushed:  # dismissed or not: a step is news
            if found.inbox_item_id is not None:
                self.push(text.push_title(name), text.push_body(incident, False), found.inbox_item_id)
            pushed = step
        if (dismissed, pushed) != (found.dismissed, found.pushed_step) or closed:
            self.store.set_notice(
                Notice(key, incident.incident_id, found.inbox_item_id, pushed, dismissed), self.clock()
            )
