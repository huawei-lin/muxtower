"""The hub's team folders: where a session of a project, of a runtime with a trust dialog, got past it
(`Session.conversed_at`, which the daemon that runs it notes), on that machine. Marked once per session, with its
project then: a session moved to another project later brings nothing there (an explicit rename renames them).
Kept when the session is archived or deleted. And the owner's per-project switch (on unless turned off).

Sessions from before team trust: the daemon that runs each notes its `conversed_at` from its transcript (live
ones), and the hub marks its own archived ones once, from their transcripts (`backfill`). A node's archived
sessions are not marked: their folders count again once a session runs there."""

import asyncio
import logging
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from pydantic import ValidationError

from muxtower.errors import Invalid
from muxtower.infra.db import Database
from muxtower.runtimes.spec import Runtime
from muxtower.sessions.directory import SessionDirectory
from muxtower.sessions.models import Session
from muxtower.sessions.ports import ArchiveRepository
from muxtower.teamtrust.conversed import conversed_since, has_team_trust

logger = logging.getLogger("muxtower.team_trust")
MARK_SECONDS = 15.0


class TeamFolders:
    """Kept on the hub (`058_team_trust.sql`)."""

    def __init__(self, db: Database) -> None:
        self.db = db

    def mark(self, session_id: str, project: str, runtime: str, node: str, folder: str) -> bool:
        with self.db.connect() as conn:
            done = conn.execute(
                """INSERT OR IGNORE INTO team_folders (session_id, project, runtime, node, folder, at)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (session_id, project, runtime, node, folder, datetime.now(UTC).isoformat()),
            )
            return done.rowcount > 0

    def marked(self) -> set[str]:
        with self.db.connect() as conn:
            return {r["session_id"] for r in conn.execute("SELECT session_id FROM team_folders")}

    def folders(self, project: str, runtime: str, node: str) -> list[str]:
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT DISTINCT folder FROM team_folders WHERE project = ? AND runtime = ? AND node = ? ORDER BY at",
                (project, runtime, node),
            )
            return [r["folder"] for r in rows]

    def enabled(self, project: str) -> bool:
        with self.db.connect() as conn:
            row = conn.execute("SELECT team_trust FROM project_trust WHERE project = ?", (project,)).fetchone()
            return row is None or bool(row["team_trust"])

    def set_enabled(self, project: str, enabled: bool) -> None:
        with self.db.connect() as conn:
            if enabled:
                conn.execute("DELETE FROM project_trust WHERE project = ?", (project,))
            else:
                conn.execute("INSERT OR REPLACE INTO project_trust (project, team_trust) VALUES (?, 0)", (project,))

    def rename_project(self, old: str, new: str) -> bool:
        """`teams/renaming.py`: the folders move to the new name; an off switch too, unless the new name has one."""
        with self.db.connect() as conn:
            moved = conn.execute("UPDATE team_folders SET project = ? WHERE project = ?", (new, old)).rowcount
            switched = conn.execute(
                "UPDATE OR IGNORE project_trust SET project = ? WHERE project = ?", (new, old)
            ).rowcount
            conn.execute("DELETE FROM project_trust WHERE project = ?", (old,))
        return bool(moved or switched)

    def backfilled(self) -> bool:
        with self.db.connect() as conn:
            return conn.execute("SELECT 1 FROM team_folders_backfill").fetchone() is not None

    def note_backfilled(self) -> None:
        with self.db.connect() as conn:
            conn.execute("INSERT INTO team_folders_backfill (done_at) VALUES (?)", (datetime.now(UTC).isoformat(),))


class TeamMarks:
    """On the hub: marks every session it lists that got past trust, and answers what a session's team folders
    are (`answer`), for the daemon that runs it to decide on."""

    def __init__(
        self,
        store: TeamFolders,
        directory: SessionDirectory,
        project_of: Callable[[Session], str],
        runtime_of: Callable[[str], Runtime | None],
        archive: ArchiveRepository | None = None,
        transcript_key: Callable[[str], str | None] = lambda runtime: None,
        active: Callable[[], bool] = lambda: True,
    ) -> None:
        self.store = store
        self.directory = directory
        self.project_of = project_of
        self.runtime_of = runtime_of
        self.archive = archive
        self.transcript_key = transcript_key
        self.active = active  # a hub (no node of another): only a hub keeps team folders

    def check(self) -> int:
        """Blocking. Marks the sessions listed that got past trust and are not marked yet; how many."""
        marked, count = self.store.marked(), 0
        for session in self.directory.list():
            if session.id in marked or session.conversed_at is None:
                continue
            if not has_team_trust(self.runtime_of(session.runtime)):
                continue
            count += self.store.mark(
                session.id, self.project_of(session), session.runtime, session.node or "", session.cwd
            )
        return count

    def backfill(self) -> int:
        """Blocking, once: the hub's own archived sessions from before, from their transcripts."""
        if self.store.backfilled() or self.archive is None:
            return 0
        marked, count = self.store.marked(), 0
        for kept in self.archive.list():
            try:
                session = Session.model_validate_json(kept.session)
            except ValidationError:
                continue
            if kept.session_id in marked or session.node or not kept.transcript:
                continue
            if not has_team_trust(self.runtime_of(session.runtime)):
                continue
            try:
                at = conversed_since(kept.transcript, self.transcript_key(session.runtime), session.created_at)
            except Exception:  # noqa: BLE001 - gone or unreadable: not marked
                logger.debug("cannot read %s for its first message", kept.transcript, exc_info=True)
                continue
            if at is not None:
                count += self.store.mark(kept.session_id, self.project_of(session), session.runtime, "", session.cwd)
        self.store.note_backfilled()
        logger.info("team trust: %d archived sessions marked as team folders", count)
        return count

    def answer(self, session_id: str) -> dict[str, Any]:
        """Blocking. What the daemon that runs `session_id` needs to decide on its trust dialog: its project, whether
        team trust is on there, and the team folders of that project and runtime on its machine."""
        self.check()
        session = self.directory.get(session_id)
        if session.archived_at:
            raise Invalid("this session is archived")
        project = self.project_of(session)
        return {
            "project": project,
            "enabled": self.store.enabled(project),
            "folders": self.store.folders(project, session.runtime, session.node or ""),
        }

    async def run_loop(self) -> None:
        backfilled = False
        while True:
            try:
                if self.active() and not backfilled:
                    backfilled = True
                    await asyncio.to_thread(self.backfill)
                if self.active():
                    await asyncio.to_thread(self.check)
            except Exception:
                logger.exception("marking team folders failed")
            await asyncio.sleep(MARK_SECONDS)
