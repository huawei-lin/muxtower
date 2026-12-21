"""Opaque generation for the side history. A thread change must also change its client cache key."""

import hashlib
import json
from uuid import UUID

from muxtower.sessions.ports import SessionRecord, SessionSource


def side_key(record: SessionRecord) -> str | None:
    if (
        record.source != SessionSource.LAUNCHED
        or record.interrupted_at
        or not record.agent_id
        or not record.launch_home
    ):
        return None
    try:
        if str(UUID(record.agent_id)) != record.agent_id:
            return None
    except ValueError:
        return None
    identity = [
        record.id,
        record.created_at.isoformat(),
        record.runtime,
        record.agent_id,
        record.launch_home,
        record.account.id if record.account else None,
    ]
    return hashlib.sha256(json.dumps(identity).encode()).hexdigest()
