"""Transcript formats: how an agent's transcript file is read. A runtime's TOML names its format (`transcript`,
a key here: keyed by format, not by runtime), and what reads a session's transcript takes the format from the
session's runtime. Only a transcript whose runtime names none (an old archive record, a runtime from before)
is told by its file's name, logged once per file."""

import logging
import os
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any, BinaryIO, Protocol

from muxtower.agents.agy import AgyTranscript, conversation_id, working_dir
from muxtower.agents.agy_files import content_file, open_content, public_file
from muxtower.agents.codex.metadata import identify, indexed, rollout_parent, rollout_prefixes

if TYPE_CHECKING:
    from muxtower.sessions.models import ConversationItem
    from muxtower.sessions.transcripts import TranscriptFormat

logger = logging.getLogger("muxtower.transcripts")

UUID_AT_END = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")

# (name, provenance, when) for each name a transcript says its session went by (`sessions/names.py`).
PastName = tuple[str, str, datetime | None]


class StoredConversation(Protocol):
    """A conversation read whole from its agent's own store (not a file of lines)."""

    @property
    def latest_seq(self) -> int: ...

    def after(self, seq: int, limit: int) -> list["ConversationItem"]: ...
    def image(self, seq: int, index: int) -> str | None: ...


@dataclass(frozen=True)
class TranscriptKind:
    key: str
    builder: Callable[[], "TranscriptFormat"]  # its lines → conversation items
    agent_id: Callable[[str], str | None]  # the agent's own id of the conversation, from the file's path
    # Its items' seq says the line they are on (`claude_conversation.SLOTS` per line), so a window or an
    # inline image reads from that line; else the file is read on from its start, a seq being a line.
    by_line: bool
    # A helper transcript returns its parent id, or an empty string when unknown.
    parent: Callable[[str], str | None] | None = None
    # For formats whose transcripts all share a basename, the folder identifies the thread.
    thread: Callable[[str], str | None] | None = None
    names: Callable[[str], list[PastName]] | None = None  # the names its file records, None: none kept
    # Kept in its agent's own store, not a file: its "transcript" is a locator (`locate`), read whole by `store`
    # (blocking; Unavailable when it cannot be read). None: a file of lines, read by `builder`.
    store: Callable[[str], StoredConversation] | None = None
    locate: Callable[[str], str | None] | None = None  # the agent's id of an ended session → its locator, if kept
    file_of: Callable[[str], str] | None = None  # a locator → the file its store is (whether it is still there)
    # Blocking. Whether its agent still keeps a locator's conversation (its store is shared: the file outlives
    # one conversation deleted in it). None: the file's being there says.
    exists: Callable[[str], bool] | None = None
    # What changes with its store's file, so `exists` is asked again only then; None: not to be told (just written).
    stamp: Callable[[str], object | None] | None = None
    # Blocking. The agent's ids of the conversations it started in a folder (cwd) within a time range (since,
    # until) and last wrote to by a time (updated_by): how a session whose id muxtower never learnt is found
    # (`sessions/finding.py`). None: not looked for.
    find: Callable[[str, datetime, datetime, datetime], list[str]] | None = None
    # Formats with a private sibling must revalidate even on a cache hit.
    public: Callable[[str], bool] | None = None
    opener: Callable[[str], BinaryIO] | None = None
    cwd: Callable[[Any], str | None] | None = None
    index_by_builder: bool = False
    # The file its lines are read from, when not the one that names it: what `stat` and `opener` both read.
    content: Callable[[str], str] | None = None
    located_images: bool = False
    identify: Callable[[str, str], tuple[str, bool, bool] | None] | None = None
    indexed: Callable[[str, str], str | None] | None = None
    # Ordered `(path, end_byte_offset)` immutable prefix segments preceding this file (e.g., paginated forks).
    prefixes: Callable[[str], list[tuple[str, int]]] | None = None

    def open(self, path: str) -> BinaryIO:
        return self.opener(path) if self.opener else open(path, "rb")

    def stat(self, path: str) -> os.stat_result:
        """Of the file `open` reads: its size and offsets are that file's."""
        return os.stat(self.content(path) if self.content else path)


def uuid_at_end(path: str) -> str | None:
    """The UUID that ends the file's name, before `.jsonl` (`<id>.jsonl`, `rollout-<time>-<id>.jsonl`)."""
    found = UUID_AT_END.search(os.path.basename(path).removesuffix(".jsonl"))
    return found.group(0) if found else None


def _claude() -> "TranscriptFormat":
    from muxtower.sessions.transcripts import ClaudeTranscript

    return ClaudeTranscript()


def _rollout() -> "TranscriptFormat":
    from muxtower.agents.codex.rollout import RolloutBuilder

    return RolloutBuilder()


def _claude_names(path: str) -> list[PastName]:
    from muxtower.sessions.names import from_claude_transcript

    return from_claude_transcript(path)


def _no_lines() -> "TranscriptFormat":
    raise ValueError("this conversation is kept in its agent's store, not in lines")


def _opencode_store(locator: str) -> StoredConversation:
    from muxtower.sources.opencode.archive import stored

    return stored(locator)


def _opencode_locate(agent_id: str) -> str | None:
    from muxtower.sources.opencode.archive import locate

    return locate(agent_id)


def _opencode_find(cwd: str, since: datetime, until: datetime, updated_by: datetime) -> list[str]:
    from muxtower.sources.opencode.archive import find

    return find(cwd, since, until, updated_by)


def _opencode_kept(locator: str) -> bool:
    from muxtower.sources.opencode.archive import kept

    return kept(locator)


def _opencode_stamp(locator: str) -> object | None:
    from muxtower.sources.opencode.archive import stamp

    return stamp(locator)


def _opencode_file(locator: str) -> str:
    from muxtower.sources.opencode.archive import SEPARATOR

    return locator.rpartition(SEPARATOR)[0]


def _opencode_id(locator: str) -> str | None:
    from muxtower.sources.opencode.archive import session_of

    return session_of(locator)


TRANSCRIPT_FORMATS: dict[str, TranscriptKind] = {
    "agy-jsonl": TranscriptKind(
        "agy-jsonl",
        AgyTranscript,
        conversation_id,
        by_line=True,
        thread=conversation_id,
        public=public_file,
        opener=open_content,
        content=content_file,
        cwd=working_dir,
        index_by_builder=True,
    ),
    "claude-jsonl": TranscriptKind("claude-jsonl", _claude, uuid_at_end, by_line=True, names=_claude_names),
    "codex-rollout": TranscriptKind(
        "codex-rollout",
        _rollout,
        uuid_at_end,
        by_line=False,
        parent=rollout_parent,
        located_images=True,
        identify=identify,
        indexed=indexed,
        prefixes=rollout_prefixes,
    ),
    "opencode-db": TranscriptKind(
        "opencode-db",
        _no_lines,
        _opencode_id,
        by_line=False,
        store=_opencode_store,
        locate=_opencode_locate,
        file_of=_opencode_file,
        exists=_opencode_kept,
        stamp=_opencode_stamp,
        find=_opencode_find,
    ),
}
SNIFFED_KEPT = 1000  # files told by name, remembered so each is logged once (a bound: then logged again)
_sniffed: set[str] = set()


def kind_of(key: str | None, path: str) -> TranscriptKind:
    """The format `key` names (the runtime's `transcript`); none: told by the file's name, logged once."""
    if key is not None and key in TRANSCRIPT_FORMATS:
        return TRANSCRIPT_FORMATS[key]
    if path.endswith(("/.system_generated/logs/transcript.jsonl", "/.system_generated/logs/transcript_full.jsonl")):
        return TRANSCRIPT_FORMATS["agy-jsonl"]
    sniffed = "codex-rollout" if os.path.basename(path).startswith("rollout-") else "claude-jsonl"
    if path not in _sniffed:
        if len(_sniffed) >= SNIFFED_KEPT:
            _sniffed.clear()
        _sniffed.add(path)
        logger.info("transcript %s: its runtime names no format; read as %s, by its name", path, sniffed)
    return TRANSCRIPT_FORMATS[sniffed]


def file_of(transcript: str, key: str | None) -> str:
    """The file a transcript is kept in: itself, or its agent's store's."""
    kind = TRANSCRIPT_FORMATS.get(key or "")
    return kind.file_of(transcript) if kind is not None and kind.file_of is not None else transcript


def agent_id_of(transcript: str | None, key: str | None = None) -> str | None:
    """The agent's own id for a session, from its transcript, as its format reads it."""
    return kind_of(key, transcript).agent_id(transcript) if transcript else None
