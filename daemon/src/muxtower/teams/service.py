"""Teams: which sessions work together (a project) and what each is for (a role), so one can find another
and hand it work without the owner saying who is who. muxtower keeps and shows them; what a role means is
the agents' business (free text, any project its own).

A session's project is worked out once, when it is first seen, from git on this machine (`checkout.py`):
its origin remote, else its repository, else its folder. An agent or the owner can move it, or rename a
project for all its sessions. Kept on the hub, which sees every session."""

import threading
from collections.abc import Callable
from dataclasses import dataclass, replace

from muxtower.errors import Invalid, NotFound
from muxtower.sessions.directory import SessionDirectory
from muxtower.sessions.models import Session
from muxtower.sessions.transcript_formats import agent_id_of
from muxtower.teams.checkout import CheckoutCache, checkout, project_of
from muxtower.teams.ports import Checkout, TeamRecord, TeamRepository
from muxtower.teams.renaming import ProjectRenames

ROLE_CHARS = 200
NOTE_CHARS = 300
PROJECT_CHARS = 120


@dataclass(frozen=True)
class Member:
    session: Session
    role: str | None
    note: str | None
    project: str
    project_source: str  # set (by an agent or the owner) | git remote | git root | folder
    checkout: Checkout | None  # for a session on this machine


def _text(value: str | None, limit: int, what: str) -> str | None:
    text = " ".join((value or "").split())
    if len(text) > limit:
        raise Invalid(f"{what} is longer than {limit} characters")
    return text or None


def fit_role(role: str, note: str | None = None) -> tuple[str, str | None]:
    """A role longer than ROLE_CHARS as a role and its note (`joined_role`), the note cut to NOTE_CHARS with
    an ellipsis. A role that fits is as it is."""
    first, whole = joined_role(role, note)
    return first, _cut(whole) or None


def joined_role(role: str, note: str | None = None) -> tuple[str, str]:
    """A role and its whole note, uncut: a role longer than ROLE_CHARS up to where its name ends (the first
    " — " or ": "), else its last clause or word that fits, the rest the note. A note given too comes first,
    the role's rest after it ("; ")."""
    text = " ".join(role.split())
    given = " ".join((note or "").split())
    if len(text) <= ROLE_CHARS:
        return text, given
    head = text[:ROLE_CHARS]
    ends = [i for i in (head.find(sep) for sep in (" — ", " – ", " - ", ": ")) if i > 0]
    cut = min(ends) if ends else max(head.rfind(sep) for sep in ("; ", ". ", ", "))
    if cut < 1:
        cut = head.rfind(" ")
    if cut < 1:
        cut = ROLE_CHARS
    first, rest = text[:cut].rstrip(" —–-:;.,"), text[cut:].lstrip(" —–-:;.,")
    return first, "; ".join(t for t in (given, rest) if t)


def _cut(note: str) -> str:
    return note if len(note) <= NOTE_CHARS else note[: NOTE_CHARS - 1].rstrip() + "…"


class TeamService:
    def __init__(
        self,
        directory: SessionDirectory,
        repo: TeamRepository,
        read: Callable[[str], Checkout] = checkout,
        transcript_of: Callable[[str], str | None] | None = None,
    ) -> None:
        self.directory = directory
        self.repo = repo
        self.checkouts = CheckoutCache(read)
        self.transcript_of = transcript_of or (lambda _: None)
        self.taken_over: Callable[[str, str], None] = lambda old, new: None  # its names follow (`names.py`)
        self.changed: Callable[[], None] = lambda: None  # a role or project changed (the lists show them)
        # A node's answer for a folder there (`place` over the link, `nodes/source.py`); None: no nodes.
        self.ask_place: Callable[[str, str], object] | None = None
        self.renames = ProjectRenames()  # what else a rename reaches, in its transaction (`renaming.py`)
        self._lock = threading.Lock()
        self._writing = threading.Lock()  # one write at a time: `place` checks and writes as one step
        self._records = repo.load()
        directory.team = self.kept
        directory.checkout = self.checkouts.get

    def kept(self, session_id: str) -> TeamRecord | None:
        """Its role and project as kept, without looking anything up (for every listing)."""
        with self._lock:
            return self._records.get(session_id)

    def _checkout(self, session: Session) -> Checkout | None:
        """Blocking (git, cached). Only a session whose folder is on this machine has one."""
        if not self.directory.owns_folder(session) or not session.cwd:
            return None
        return self.checkouts.get(session.cwd)

    def _known_as(self, session: Session, record: TeamRecord | None) -> TeamRecord | None:
        """Its record with the agent's own id, once that is known: a session nobody gave a role or a project
        yet that resumes one muxtower knew (by that id) takes over that one's role and project."""
        agent = None
        if self.directory.owns_folder(session):
            key = self.directory.local.transcript_key(session.runtime)
            agent = agent_id_of(self.transcript_of(session.id), key)
        if agent and session.account_id:
            agent = self._scoped_agent(session, agent)
        if agent is None or (record is not None and record.agent_id == agent):
            return record
        untouched = record is None or (record.role is None and (record.project is None or record.project_auto))
        with self._lock:
            was = next((r for r in self._records.values() if r.agent_id == agent and r.session_id != session.id), None)
        if untouched and was is not None:
            record = replace(was, session_id=session.id)
            self.taken_over(was.session_id, session.id)
        else:
            record = replace(record or TeamRecord(session.id), agent_id=agent)
        self._save(record)
        return record

    @staticmethod
    def _scoped_agent(session: Session, agent_id: str) -> str:
        return (
            f"{session.node or ''}/{session.runtime}/{session.account_id}/{agent_id}"
            if session.account_id
            else agent_id
        )

    def resumed(self, session_id: str, agent_id: str) -> None:
        """A session started to resume the agent's `agent_id`: it is that one again, role and project kept."""
        agent_id = self._scoped_agent(self.directory.get(session_id), agent_id)
        with self._lock:
            was = next((r for r in self._records.values() if r.agent_id == agent_id), None)
        if was:
            self.taken_over(was.session_id, session_id)
        self._save(replace(was, session_id=session_id) if was else TeamRecord(session_id, agent_id=agent_id))

    def carried(self, old: str, new: str, agent_id: str) -> None:
        """A session that goes on as another (Continue in terminal): its role, note and project, and its names."""
        with self._lock:
            was = self._records.get(old)
        self.taken_over(old, new)
        self._save(replace(was, session_id=new, agent_id=agent_id) if was else TeamRecord(new, agent_id=agent_id))

    def member(self, session: Session) -> Member:
        """Blocking (git). A session as a team sees it; its project worked out (and kept) on first sight."""
        with self._lock:
            record = self._records.get(session.id)
        record = self._known_as(session, record)
        found = self._checkout(session)
        if record is None or record.project is None:
            if found is not None:
                self.place(session.id, found.project, found.source)
            record = self.kept(session.id)
        if record is None or record.project is None:
            if session.node is not None and session.project:
                project = session.project
                source: str = session.project_source or ("git" if session.project_auto else "set")
            else:
                elsewhere = self._elsewhere(session)
                project = elsewhere.project if elsewhere else session.folder or "?"
                source = elsewhere.source if elsewhere else "folder"
            return Member(
                session, record.role if record else None, record.note if record else None, project, source, None
            )
        if record.project_auto and found is None:  # the kept source describes a checkout we cannot read here
            source = record.project_source or "git"
        else:
            same = found is not None and found.project == record.project
            source = ("git" if not same else found.source) if record.project_auto and found else "set"
        return Member(session, record.role, record.note, record.project, source, found)

    @staticmethod
    def _elsewhere(session: Session) -> Checkout | None:
        """Its project worked out without git here: from what git said where it runs, else its folder's name.
        None: no folder."""
        git = session.git
        found = project_of(git.repo if git else None, git.remote if git else None, session.folder or "")
        return found if found.project else None

    def derived(self, session: Session) -> Checkout | None:
        """Blocking (git, or asking its node). The project muxtower works out for it by itself, whatever is
        kept: what it is in when nobody sets one. None: not known (no folder, or its node did not answer)."""
        found = self._checkout(session)
        if found is not None:
            return found
        if session.node is not None:  # worked out on its node, where the folder is
            with self._lock:
                record = self._records.get(session.id)
            if (record is None or record.project is None) and session.project and session.project_auto:
                return Checkout(session.project, session.project_source or "git")
            if session.git is None:  # its first view (just created) says nothing of git yet: never guessed
                return self._asked(session.node, session.cwd)
        return self._elsewhere(session)

    def _asked(self, node: str, cwd: str) -> Checkout | None:
        """The node's own answer for a folder there (`place`: git there, or none when in no repository)."""
        if self.ask_place is None or not cwd:
            return None
        try:
            answer = self.ask_place(node, cwd)
        except Exception:  # noqa: BLE001 - offline, slow or too old: not known
            return None
        if isinstance(answer, dict) and isinstance(answer.get("project"), str) and answer["project"]:
            return Checkout(answer["project"], str(answer.get("source") or "git"))
        return project_of(None, None, cwd) if answer is None else None

    def join(self, session_id: str, project: str) -> Member:
        """A session just started, in `project` (asked by whoever started it): kept automatic when that is
        the project its folder works out by itself, unless a project of that name was set on purpose (on
        some other session), which it then joins as set. So a session started "here" in a folder outside git
        stays in that folder, and one started in a repository moves with git like the others there."""
        name = _text(project, PROJECT_CHARS, "a project name")
        if name is None:
            raise Invalid("a project needs a name")
        session = self.directory.get(session_id)
        auto = self.derived(session)
        with self._lock:
            chosen = any(
                r.project == name and not r.project_auto for r in self._records.values() if r.session_id != session.id
            )
        if auto is None or auto.project != name or chosen:
            return self.set_project(session_id, name)[0]
        self.automatic(session_id)
        if session.node is not None:  # its node's report may not say yet: kept now, as worked out there
            self.place(session.id, auto.project, auto.source)
        return self.member(self.directory.get(session_id))

    def automatic(self, session_id: str) -> Member:
        """Its project back to what muxtower works out (`derived`): set by nobody, it follows its folder."""
        session = self.directory.get(session_id)
        with self._lock:
            record = self._records.get(session.id)
        if record is not None and record.project is not None:
            self._save(replace(record, project=None, project_auto=False, project_source=None))
        return self.member(self.directory.get(session_id))  # as listed without what was kept; placed anew

    def place(self, session_id: str, project: str, source: str) -> bool:
        """Keeps a project worked out from Git where the session lives, when it has none kept yet."""
        with self._writing:
            with self._lock:
                record = self._records.get(session_id)
            if record is not None and record.project is not None:
                return False
            self._write(replace(record or TeamRecord(session_id), project=project, project_auto=True,
                                project_source=source))  # fmt: skip
        self.changed()
        return True

    def _write(self, record: TeamRecord) -> TeamRecord | None:
        """Stores it; returns what it replaces."""
        self.repo.save(record)
        with self._lock:
            before = self._records.get(record.session_id)
            self._records[record.session_id] = record
        return before

    def _save(self, record: TeamRecord) -> None:
        with self._writing:
            before = self._write(record)
        if before is None or (before.role, before.note, before.project) != (record.role, record.note, record.project):
            self.changed()

    def members(self) -> list[Member]:
        """Blocking. Every session that is not archived, as a team member."""
        return [self.member(s) for s in self.directory.list() if not s.archived_at]

    def set_role(self, session_id: str, role: str | None, note: str | None) -> Member:
        session = self.directory.get(session_id)
        with self._lock:
            record = self._records.get(session.id) or TeamRecord(session.id)
        self._save(
            replace(record, role=_text(role, ROLE_CHARS, "a role"), note=_text(note, NOTE_CHARS, "a role's note"))
        )
        return self.member(session)

    def set_project(self, session_id: str, project: str, rename: bool = False) -> tuple[Member, int]:
        """Moves the session to `project`, or (`rename`) renames its project for all its sessions; returns the
        session and how many sessions moved."""
        name = _text(project, PROJECT_CHARS, "a project name")
        if name is None:
            raise Invalid("a project needs a name")
        session = self.directory.get(session_id)
        current = self.member(session)
        if not rename:
            with self._lock:
                record = self._records.get(session.id) or TeamRecord(session.id)
            self._save(replace(record, project=name, project_auto=False, project_source=None))
            return self.member(session), 1
        old = current.project
        moved = [m for m in self.members() if m.project == old]
        with self._lock:  # kept for each: one only worked out from its folder is kept from now on too
            records = [
                replace(self._records.get(m.session.id) or TeamRecord(m.session.id), project=name,
                        project_auto=False, project_source=None)
                for m in moved
            ]  # fmt: skip
        with self._writing, self.renames.transaction():  # one commit: the sessions and everything kept by the name
            for record in records:
                self.repo.save(record)
            self.repo.rename_project(old, name)  # also the archived ones
            topics = self.renames.rename(old, name)
            with self._lock:
                self._records.update({r.session_id: r for r in records})
                for record in self._records.values():
                    if record.project == old:
                        record.project, record.project_auto, record.project_source = name, False, None
        self.changed()
        self.renames.announce(topics)
        return self.member(session), len(moved)

    def find(self, session_id: str) -> Member:
        try:
            return self.member(self.directory.get(session_id))
        except NotFound:
            raise NotFound(f"no session {session_id}") from None
