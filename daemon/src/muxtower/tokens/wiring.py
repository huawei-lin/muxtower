"""Token usage wired to this daemon's sessions: which logs to read (each live pane's transcript, by its
runtime's `[usage]`), and a session's detail. A runtime without `[usage]` is read for nothing.

A runtime whose reader reads its agent's store (`readers.py` "store") has no transcript file while it runs: what
is read is the conversation its pane shows (`SessionRecord.agent_id`, which the link keeps) located as its archive
locates it (its transcript format's `locate`), and the others its pane showed before (a /new, a switch: the
`session_agent_ids` kept for it), which stay counted."""

from collections.abc import Callable
from datetime import tzinfo
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from muxtower.agents.home import agent_home
from muxtower.errors import Invalid, NotFound
from muxtower.infra.db import Database
from muxtower.runtimes.spec import RuntimeConfig
from muxtower.sessions.archive import SessionArchive
from muxtower.sessions.models import Session
from muxtower.sessions.ports import SessionRecord
from muxtower.sessions.service import SessionService
from muxtower.sessions.transcript_formats import TRANSCRIPT_FORMATS, agent_id_of
from muxtower.sessions.transcripts import thread_of
from muxtower.tokens.in_use import in_use
from muxtower.tokens.models import ModelInUse, SessionUsage
from muxtower.tokens.readers import USAGE_READERS, source_of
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
        """Every live session here whose runtime reads usage, with its transcript now (None: none known, as while it
        sleeps)."""
        found = []
        for record in self.sessions.repo.list():
            runtime = self.sessions.runtime_of(record)
            if runtime is None or (usage := runtime.config.usage) is None:
                continue
            spec, also = runtime.config, tuple[str, ...]()
            if source_of(usage.reader) == "store":
                path = self._located(spec, record.agent_id)
                others = [a for a in self.sessions.repo.agent_ids_of(record.id) if a != record.agent_id]
                also = tuple(p for p in (self._located(spec, other) for other in others) if p)
            else:
                path = self.sessions.transcript_of(record.id)
            home = record.account.root if record.account else agent_home(spec)
            thread = (agent_id_of(path, spec.transcript) or thread_of(path)) if path else None
            found.append(Watched(record.id, usage, path, thread, _source(spec), home, record.cwd, also))
        return found

    @staticmethod
    def _located(spec: RuntimeConfig, agent_id: str | None) -> str | None:
        """Blocking. Where the agent's store keeps its conversation `agent_id`, as its archive finds it."""
        kind = TRANSCRIPT_FORMATS.get(spec.transcript or "")
        return kind.locate(agent_id) if kind is not None and kind.locate is not None and agent_id else None

    def in_use(self, session: Session) -> ModelInUse | None:
        """The model it works with now (`in_use.py`), for its card: what its logs said as last read."""
        runtime = self.sessions.runtimes.get(session.runtime)
        usage = runtime.config.usage if runtime else None
        return in_use(
            self.service.in_use(session.id), session.model, session.effort, self.sessions.options_at.get(session.id),
            usage is not None and USAGE_READERS[usage.reader](None).effort_in_model,
        )  # fmt: skip

    def _now(self, session: Session, spec: RuntimeConfig, record: SessionRecord | None) -> str | None:
        """The session's log now: its transcript, or its conversation in its agent's store."""
        assert spec.usage is not None
        if source_of(spec.usage.reader) == "store":
            return self._located(spec, record.agent_id if record else None)
        return self.sessions.transcript_of(session.id)

    def detail(self, session: Session, zone: str | None) -> SessionUsage:
        """Blocking. NotFound for a session whose runtime reads no usage; Invalid for an unknown zone."""
        runtime = self.sessions.runtimes.get(session.runtime)
        if runtime is None or runtime.config.usage is None:
            raise NotFound("no token usage is read for this session")
        try:
            days_zone, zone_name = (ZoneInfo(zone), zone) if zone else (owner := self.owner_zone(), str(owner))
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise Invalid(f"no time zone {zone!r}") from exc
        path = None if session.archived_at else self._now(session, runtime.config, self.sessions.repo.get(session.id))
        watched = Watched(session.id, runtime.config.usage, path, None, _source(runtime.config))
        found = self.service.detail(watched, days_zone, zone_name)
        if USAGE_READERS[runtime.config.usage.reader](None).records_cost:
            found.recorded_by = runtime.config.label or session.runtime  # whose own figure it is, in its words
        return found
