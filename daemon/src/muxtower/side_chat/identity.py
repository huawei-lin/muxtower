"""Opaque generation for the side history. A thread change must also change its client cache key."""

import hashlib
import json
from uuid import UUID

from muxtower.sessions.ports import SessionRecord, SessionSource


def side_key(record: SessionRecord) -> str | None:
    """Every session still running has one, however it came to muxtower."""
    if record.interrupted_at:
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


def forkable(record: SessionRecord) -> bool:
    """Its thread can be copied: muxtower launched it, so its login folder is recorded, and its conversation is
    known. Any other session is asked about with its recent messages instead."""
    if record.source != SessionSource.LAUNCHED or not record.agent_id or not record.launch_home:
        return False
    try:
        return str(UUID(record.agent_id)) == record.agent_id
    except ValueError:
        return False
