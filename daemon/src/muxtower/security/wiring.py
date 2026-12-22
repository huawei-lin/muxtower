"""Security incidents put together (`app.py`): the service, who tells the owner (this daemon, or its hub), and
the nodes' `security` events heard as a hub."""

import asyncio
import logging
import threading
from collections.abc import Callable
from typing import Any

from pydantic import TypeAdapter, ValidationError

from muxtower.inbox.store import InboxStore
from muxtower.inbox.system import SystemItems
from muxtower.infra.audit import AuditLog
from muxtower.infra.db import Database
from muxtower.nodes.api import NodeApi
from muxtower.nodes.hub import Nodes
from muxtower.security.events import SecurityEventLog
from muxtower.security.models import SUMMARY_ADDRESSES, IncidentSummary
from muxtower.security.notices import IncidentNotices
from muxtower.security.service import IncidentService
from muxtower.security.store import IncidentStore

logger = logging.getLogger("muxtower")
_TOLD = TypeAdapter(list[IncidentSummary])
MAX_TOLD = 4  # a node tells two (its open incident, the one that ended last); more is not a node of ours


class NodeIncidents:
    """A hub's: each node's latest `security` event, told to the owner in a thread, one at a time and newest last,
    so a slow write never lets an older event overwrite a newer one."""

    def __init__(self, notices: IncidentNotices) -> None:
        self.notices = notices
        self._latest: dict[str, list[IncidentSummary]] = {}
        self._pending = threading.Lock()
        self._telling = threading.Lock()
        self._tasks: set[asyncio.Task[None]] = set()

    def heard(self, name: str, data: Any) -> None:
        """On the event loop."""
        try:
            told = _TOLD.validate_python(data)[:MAX_TOLD]
        except ValidationError:
            logger.warning("node %s sent a security event that could not be read", name)
            return
        with self._pending:
            # A summary is the top SUMMARY_ADDRESSES, whatever a node sends: kept so in the hub's Todo item.
            self._latest[name] = [
                s.model_copy(update={"daemon": name, "addresses": s.addresses[:SUMMARY_ADDRESSES]}) for s in told
            ]
        task = asyncio.create_task(asyncio.to_thread(self.tell))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def tell(self) -> None:
        """Blocking."""
        with self._telling:
            with self._pending:
                latest, self._latest = self._latest, {}
            for name, told in latest.items():
                for incident in told:
                    try:
                        self.notices.tell(incident)
                    except Exception:
                        logger.exception("security incidents: could not tell of node %s's", name)


def wire_incidents(
    db: Database, audit: AuditLog, inbox_store: InboxStore, inbox_changed: Callable[[], None],
    push: Callable[[str, str, int], int], daemon_name: str, has_hub: Callable[[], bool], nodes: Nodes,
    node_api: NodeApi,
) -> tuple[IncidentService, SecurityEventLog]:  # fmt: skip
    store = IncidentStore(db)
    notices = IncidentNotices(store, SystemItems(inbox_store, audit, inbox_changed), push, daemon_name)
    service = IncidentService(store, audit)
    # A node with a hub tells the hub (its link's `security` event); the hub, or a daemon alone, tells the owner.
    service.tell_owner = lambda: None if has_hub() else notices.tell
    node_api.incidents = service
    nodes.security = NodeIncidents(notices).heard
    return service, SecurityEventLog(db)
