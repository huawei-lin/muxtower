"""Token usage wired to this daemon's sessions: which logs to read (each live pane's transcript, by its
runtime's `[usage]`), and a session's detail. A runtime without `[usage]` is read for nothing."""

from collections.abc import Callable
from datetime import tzinfo
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from muxtower.agents.home import agent_home
from muxtower.errors import Invalid, NotFound
from muxtower.infra.db import Database
from muxtower.runtimes.spec import RuntimeConfig
from muxtower.sessions.archive import SessionArchive
from muxtower.sessions.models import Session
from muxtower.sessions.service import SessionService
from muxtower.sessions.transcript_formats import agent_id_of
from muxtower.sessions.transcripts import thread_of
from muxtower.tokens.models import SessionUsage
from muxtower.tokens.service import TokenUsage, Watched
from muxtower.tokens.store import TokenStore


def _source(spec: RuntimeConfig) -> str:
    assert spec.usage is not None
    return f"{spec.display_label} logs ({spec.usage.reader})"


class LocalTokens:
    def __init__(
        self, db: Database, sessions: SessionService, archive: SessionArchive, owner_zone: Callable[[], tzinfo]
    ) -> None:
        self.sessions = sessions
        self.archive = archive
        self.owner_zone = owner_zone
        self.service = TokenUsage(TokenStore(db), self.watched)
        archive.deleted = self.service.forget
        sessions.forgotten = self.forgotten

    def forgotten(self, session_id: str) -> None:
        """Its record went: what was counted goes too, unless its archived copy keeps it (archiving closes the pane
        after it keeps the copy)."""
        if self.archive.record(session_id) is None:
            self.service.forget(session_id)

    def kept(self) -> set[str]:
        """Every session muxtower keeps here: live (or interrupted), archived, and held while started again
        (`resuming`: one there only, its start failed, is put back with what was counted)."""
        live = {r.id for r in self.sessions.repo.list()}
        return live | {r.session_id for r in self.archive.repo.list()} | set(self.archive.repo.holds())

    def watched(self) -> list[Watched]:
        """Every live session here whose runtime reads usage, with its transcript now."""
        found = []
        for record in self.sessions.repo.list():
            runtime = self.sessions.runtime_of(record)
            if runtime is None or (usage := runtime.config.usage) is None:
                continue
            path = self.sessions.transcript_of(record.id)
            if not path:
                continue
            spec = runtime.config
            home = record.account.root if record.account else agent_home(spec)
            thread = agent_id_of(path, spec.transcript) or thread_of(path)
            found.append(Watched(record.id, usage, path, thread, _source(spec), home, record.cwd))
        return found

    def detail(self, session: Session, zone: str | None) -> SessionUsage:
        """Blocking. NotFound for a session whose runtime reads no usage; Invalid for an unknown zone."""
        runtime = self.sessions.runtimes.get(session.runtime)
        if runtime is None or runtime.config.usage is None:
            raise NotFound("no token usage is read for this session")
        try:
            days_zone, zone_name = (ZoneInfo(zone), zone) if zone else (owner := self.owner_zone(), str(owner))
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise Invalid(f"no time zone {zone!r}") from exc
        path = None if session.archived_at else self.sessions.transcript_of(session.id)
        watched = Watched(session.id, runtime.config.usage, path, None, _source(runtime.config))
        return self.service.detail(watched, days_zone, zone_name)
