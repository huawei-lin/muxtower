"""Every name a session went by, offered when renaming it (GET /v1/sessions/{id}/names): the ones muxtower
gave, the titles its agent made itself (Claude Code's, again after a compaction or a restart; a Codex
thread's), the ones the owner set in the agent (`/rename`) and Remote Control's titles. A name seen again is
only seen later.

Each is kept with where it came from (`source`): "muxtower", "agent", "set in agent", "remote control". Rows
from before the agent's own were neutral say "claude", "codex" or "set in claude", read as their neutral
form (`ALIASES`). What the app shows for it (`source_label`) is said by the session's runtime label.

A session's past names from before this was kept are read from its transcript once, when first asked for, as
its format reads them (`transcript_formats.py`: Claude Code's `ai-title` and `custom-title` lines, timed by
the nearest line before them that has a time). A session that takes over another (resumed under a new id)
takes over its names too."""

import json
import threading
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from muxtower.infra.db import Database
from muxtower.sessions.transcript_formats import kind_of

MUXTOWER, AGENT, SET_IN_AGENT, REMOTE_CONTROL = "muxtower", "agent", "set in agent", "remote control"
# Provenance written before it was neutral: the agent named, now said by the session's runtime label.
ALIASES = {"claude": AGENT, "codex": AGENT, "set in claude": SET_IN_AGENT}
OFFERED = 10
WRITE_AGAIN_SECONDS = 300  # a name seen again is written at most this often (every listing sees it)


@dataclass(frozen=True)
class NameSeen:
    name: str
    source: str
    last_seen: datetime


def source_label(source: str, runtime_label: str | None) -> str:
    """What the app shows for where a name came from, its agent said by its runtime's label."""
    agent = runtime_label or "the agent"
    return {
        MUXTOWER: "earlier name",
        AGENT: f"{agent}'s title",
        SET_IN_AGENT: f"set in {agent}",
        REMOTE_CONTROL: "Remote Control title",
    }.get(ALIASES.get(source, source), source)


def from_claude_transcript(path: str) -> list[tuple[str, str, datetime | None]]:
    """Blocking. (name, source, when) for each title line of a Claude Code transcript."""
    found: list[tuple[str, str, datetime | None]] = []
    at: datetime | None = None
    try:
        with Path(path).open(encoding="utf-8", errors="replace") as lines:
            for line in lines:
                if '"timestamp"' not in line and "-title" not in line:
                    continue
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue
                if isinstance(stamp := entry.get("timestamp"), str):
                    try:
                        at = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
                    except ValueError:
                        pass
                kind = entry.get("type")
                if kind == "ai-title" and isinstance(t := entry.get("aiTitle"), str) and t.strip():
                    found.append((t.strip(), AGENT, at))
                elif kind == "custom-title" and isinstance(t := entry.get("customTitle"), str) and t.strip():
                    found.append((t.strip(), SET_IN_AGENT, at))
    except OSError:
        return []
    return found


class SessionNames:
    def __init__(self, db: Database) -> None:
        self.db = db
        self._lock = threading.Lock()
        self._written: dict[tuple[str, str], float] = {}  # (session, name) -> when last written
        self._read: set[str] = set()  # sessions whose transcript was read for past names
        self._latest_agent: dict[str, str | None] = {}

    def note(self, session_id: str, name: str | None, source: str, when: datetime | None = None) -> None:
        name = " ".join((name or "").split())[:200]
        if not name:
            return
        key = (session_id, name)
        with self._lock:
            if when is None and time.monotonic() - self._written.get(key, -1e9) < WRITE_AGAIN_SECONDS:
                return
            self._written[key] = time.monotonic()
            self._latest_agent.pop(session_id, None)
        at = (when or datetime.now(UTC)).isoformat()
        with self.db.connect() as conn:
            conn.execute(
                "INSERT INTO session_names (session_id, name, source, first_seen, last_seen) VALUES (?, ?, ?, ?, ?)"
                " ON CONFLICT(session_id, name) DO UPDATE SET"
                " last_seen = MAX(last_seen, excluded.last_seen), first_seen = MIN(first_seen, excluded.first_seen)",
                (session_id, name, source, at, at),
            )

    def latest_agent(self, session_id: str) -> str | None:
        """Its most recently seen agent-provided name (excluding muxtower renames), cached in memory."""
        with self._lock:
            if session_id in self._latest_agent:
                return self._latest_agent[session_id]
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT name FROM session_names WHERE session_id = ? AND source != ? ORDER BY last_seen DESC LIMIT 1",
                (session_id, MUXTOWER),
            ).fetchone()
        found = row["name"] if row else None
        with self._lock:
            if len(self._latest_agent) >= 2048:
                self._latest_agent.clear()
            self._latest_agent[session_id] = found
        return found

    def backfill(self, session_id: str, transcript: str | None, transcript_key: str | None = None) -> None:
        """Blocking. Its past names from its transcript, once, as its format reads them (`transcript_key`:
        its runtime's; a format that keeps none gives none)."""
        with self._lock:
            if session_id in self._read or not transcript:
                return
            self._read.add(session_id)
        reader = kind_of(transcript_key, transcript).names
        for name, source, at in reader(transcript) if reader else []:
            self.note(session_id, name, source, at or datetime.fromtimestamp(Path(transcript).stat().st_mtime, UTC))

    def inherit(self, old: str, new: str) -> None:
        """A session that takes over another (resumed under a new id) takes over its names."""
        if old == new:
            return
        with self._lock:
            self._latest_agent.pop(new, None)
        with self.db.connect() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO session_names (session_id, name, source, first_seen, last_seen)"
                " SELECT ?, name, source, first_seen, last_seen FROM session_names WHERE session_id = ?",
                (new, old),
            )

    def offered(self, session_id: str, current: str) -> list[NameSeen]:
        """Its other names, latest first, at most OFFERED."""
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT name, source, last_seen FROM session_names WHERE session_id = ? AND name != ?"
                " ORDER BY last_seen DESC LIMIT ?",
                (session_id, " ".join(current.split()), OFFERED),
            ).fetchall()
        return [
            NameSeen(r["name"], ALIASES.get(r["source"], r["source"]), datetime.fromisoformat(r["last_seen"]))
            for r in rows
        ]
