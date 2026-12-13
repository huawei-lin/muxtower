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
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from muxtower.sessions.transcripts import TranscriptFormat

logger = logging.getLogger("muxtower.transcripts")

UUID_AT_END = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")

# (name, provenance, when) for each name a transcript says its session went by (`sessions/names.py`).
PastName = tuple[str, str, datetime | None]


@dataclass(frozen=True)
class TranscriptKind:
    key: str
    builder: Callable[[], "TranscriptFormat"]  # its lines → conversation items
    agent_id: Callable[[str], str | None]  # the agent's own id of the conversation, from the file's path
    # Its items' seq says the line they are on (`claude_conversation.SLOTS` per line), so a window or an
    # inline image reads from that line; else the file is read on from its start, a seq being a line.
    by_line: bool
    names: Callable[[str], list[PastName]] | None = None  # the names its file records, None: none kept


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


TRANSCRIPT_FORMATS: dict[str, TranscriptKind] = {
    "claude-jsonl": TranscriptKind("claude-jsonl", _claude, uuid_at_end, by_line=True, names=_claude_names),
    "codex-rollout": TranscriptKind("codex-rollout", _rollout, uuid_at_end, by_line=False),
}
SNIFFED_KEPT = 1000  # files told by name, remembered so each is logged once (a bound: then logged again)
_sniffed: set[str] = set()


def kind_of(key: str | None, path: str) -> TranscriptKind:
    """The format `key` names (the runtime's `transcript`); none: told by the file's name, logged once."""
    if key is not None and key in TRANSCRIPT_FORMATS:
        return TRANSCRIPT_FORMATS[key]
    sniffed = "codex-rollout" if os.path.basename(path).startswith("rollout-") else "claude-jsonl"
    if path not in _sniffed:
        if len(_sniffed) >= SNIFFED_KEPT:
            _sniffed.clear()
        _sniffed.add(path)
        logger.info("transcript %s: its runtime names no format; read as %s, by its name", path, sniffed)
    return TRANSCRIPT_FORMATS[sniffed]


def agent_id_of(transcript: str | None, key: str | None = None) -> str | None:
    """The agent's own id for a session, from its transcript, as its format reads it."""
    return kind_of(key, transcript).agent_id(transcript) if transcript else None
