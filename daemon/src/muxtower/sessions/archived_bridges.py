"""The Remote Control sessions of archived muxtower sessions: one agent reached two ways ends as one.

A tmux pane's Claude Code that runs Remote Control has a Remote Control session (its bridge), and a new one
each time Remote Control reconnects; each is kept as the pane's (`session_remote_ids`, `note_remote_ids`).
While the pane lives they are folded into its entry. Once it is archived, every one of them is that archived
entry: none is listed on its own (nor under Archived, if one was kept apart before), Remote Control writing to
one again never takes the pane's entry back out of the archive (`SessionArchive.revive`), and asked for by id
it answers with the archived entry, unless it has an archived entry of its own (`duplicate`). Both records are
kept in the database, so a restart changes nothing. The bridges are archived on Remote Control too, in the
background, once they run nowhere (`ended_bridges.py`)."""

import json
from collections.abc import Iterable

from muxtower.sessions.models import Session
from muxtower.sessions.ports import ArchiveRecord


def archived_owners(archived: Iterable[str], listed: Iterable[Session]) -> set[str]:
    """The archived sessions: those kept here (`archived`, every record, listed or not), and a node's,
    which its node lists as archived."""
    return set(archived) | {s.id for s in listed if s.archived_at}


def bridges_of(remote_ids: dict[str, str], archived: set[str]) -> dict[str, str]:
    """Each Remote Control session whose muxtower session is archived, to that session."""
    return {remote: owner for remote, owner in remote_ids.items() if owner in archived and remote != owner}


def _readable(record: ArchiveRecord) -> bool:
    return record.transcript is not None or bool(json.loads(record.items or "[]"))


def duplicate(
    bridge: Session, record: ArchiveRecord, owner: Session | None, owner_record: ArchiveRecord | None
) -> bool:
    """Whether a bridge archived on its own (before it was known as its session's) holds nothing its archived
    session does not: nothing to read, the same transcript, or the same last reply (the same conversation, seen
    through Remote Control). One that holds another part of the conversation (before a /clear, a resume) is not:
    it stays listed under Archived, its history reachable."""
    if not _readable(record):
        return True
    if owner is None:
        return False
    if record.transcript is not None and owner_record is not None and record.transcript == owner_record.transcript:
        return True
    return bool(bridge.last_message) and bridge.last_message == owner.last_message
