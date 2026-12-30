"""What the sources leave open about a session, filled in by the directory that lists it (pure)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from muxtower.sessions.merged import deeper
from muxtower.sessions.models import Capabilities, GitPlace, NotifyLevel, Placement, Session, SessionRole
from muxtower.sessions.ports import SessionSource

# Sources whose sessions, archived, end in the agent's own service (`Capabilities.archive_ends_agent_history`).
AGENT_HISTORY_SOURCES = frozenset({SessionSource.CODEX, SessionSource.CODEX_SHARED})

if TYPE_CHECKING:
    from muxtower.sessions.directory import SessionDirectory


def _caps(update: dict[str, object], session: Session) -> Capabilities:
    """Its capabilities as decorated so far."""
    caps = update.get("capabilities", session.capabilities)
    assert isinstance(caps, Capabilities)
    return caps


def decorate(session: Session, directory: SessionDirectory) -> Session:
    """The machine, folder and origin of everything that runs on this daemon, the account it runs as,
    the owner's marks (unread, hidden, pinned, where they placed it, which pushes it sends), the reply summary,
    the concierge role. A node's session keeps where its node says it runs and as whom."""
    d = directory
    update: dict[str, object] = {}
    # What a node sent is its own (it knows its runtimes); an older node sends none: this daemon's, if it knows it.
    if session.runtime_label is None and (runtime := d.local.runtimes.get(session.runtime)):
        update["runtime_label"] = runtime.config.display_label
    # A node's session without a mark of its node's own: this daemon's for that runtime, if it has one.
    if session.runtime_icon is None and (runtime := d.local.runtimes.get(session.runtime)) and runtime.icon:
        update["runtime_icon"] = runtime.icon.id
    sent = session.capabilities
    older: dict[str, object] = {}
    if session.node is not None and session.source in AGENT_HISTORY_SOURCES:
        # Compat for a node from before these fields (it sends none): its Codex threads still end in Codex
        # when archived, and its headless ones still say so. Goes when nodes/protocol.py OLDEST rises past
        # the releases that added them.
        if "archive_ends_agent_history" not in sent.model_fields_set:
            older["archive_ends_agent_history"] = True
        if "headless" not in sent.model_fields_set and session.source is SessionSource.CODEX:
            older["headless"] = True
    if older:
        update["capabilities"] = sent.model_copy(update=older)
    marks = d.marks.get(session.id) if d.marks else None
    if d.marks and marks:
        # About the agent's output since the owner looked, not any event (a restart reconnects things).
        update["unread"] = d.marks.unread(session.id, session.unread, session.output_at or session.updated_at)
        update["finished_at"] = marks.finished_at
        update["hidden"] = marks.hidden
        update["pinned"] = marks.pinned
        update["notify"] = NotifyLevel(marks.notify)
        update["auto_read"] = marks.auto_read
    if session.node is None:
        if session.source != SessionSource.REMOTE_CONTROL:
            update.update(machine=d.hub_name or session.machine, on_host=True)
        elif d.processes and (process := d.processes.running().get(session.id)):
            # Its process is here, or on a node (which says so without listing it: `nodes/processes.py`).
            here = process.machine is None
            update.update(machine=process.machine or d.hub_name or session.machine, on_host=here)
            # Listed where it started (its process's folder), however far its agent went in since.
            update["cwd"] = process.cwd or session.cwd
            update["folder_cwd"] = process.folder_cwd
            update["working_dir"] = deeper(process.cwd, session.cwd) or session.working_dir
            update["origin"] = process.origin or session.origin  # what Claude Code says beats the tags
            if process.git and not here:  # read on its node, which runs git where the folder is
                update["git"] = process.git
        if d.token_context and not session.archived_at and (context := d.token_context(session.id)):
            update["context"] = context  # a node's session: its node says
        if d.model_in_use and not session.archived_at:  # archived: as it was kept
            update["in_use"] = d.model_in_use(session)
        if session.account_id is None and d.accounts and (account := d.accounts(session)):
            update["account"] = account
    if d.summaries and (summary := d.summaries.lookup(session.last_message)):
        update["reply_summary"] = summary
    if marks and (marks.machine or marks.folder):  # the owner knows best
        update["placement"] = Placement(machine=marks.machine, folder=marks.folder)
        update["machine"] = marks.machine or update.get("machine", session.machine)
        update["cwd"] = marks.folder or update.get("cwd", session.cwd)
        if marks.folder or (marks.machine and marks.machine != session.machine):
            update["folder_cwd"] = None
    if d.team and (team := d.team(session.id)):  # kept on the hub; a node's own say is kept otherwise
        update.update(team_role=team.role, team_note=team.note)
        if team.project is not None:
            update.update(project=team.project, project_auto=team.project_auto)
            update["project_source"] = team.project_source if team.project_auto else "set"
    placed = session.model_copy(update=update)
    if d.checkout and d.owns_folder(placed) and placed.cwd and (found := d.checkout(placed.cwd)).repo and found.root:
        update["git"] = GitPlace(repo=found.repo, worktree=found.root, branch=found.branch, remote=found.remote)
    if update.get("project_auto") and update.get("project_source") is None:  # worked out before it was kept
        update["project_source"] = _guessed_source(str(update.get("project")), session.cwd)
    if d.writing and session.node is None and not session.archived_at and (writing := d.writing(session.id)):
        update["also_writing"] = writing
    if d.trigger_asks and not session.archived_at and (asks := d.trigger_asks(session.id)):
        update["trigger_approvals"] = asks  # kept on the hub, which lists a node's sessions too
    if session.archived_at:
        if session.active_triggers:
            update["active_triggers"] = []
    elif d.active_triggers and (active := d.active_triggers(session.id, placed.team_role, placed.project)):
        update["active_triggers"] = active
    if d.concierge_id and session.id == d.concierge_id:
        update["role"] = SessionRole.CONCIERGE
        update["capabilities"] = _caps(update, session).model_copy(update={"archive": False})  # it is restarted
    if d.continuing and session.source == SessionSource.REMOTE_CONTROL and session.node is None:
        offered, why = d.continuing(session.model_copy(update=update))  # where it runs, as decorated
        if offered:
            update["capabilities"] = _caps(update, session).model_copy(update={"continue_terminal": True})
            update["continue_blocked"] = why
    return session.model_copy(update=update) if update else session


def _guessed_source(project: str, cwd: str) -> str:
    """Where a project worked out before its source was kept came from, by its name: `owner/repo` is a
    remote's; the name of the folder it started in, that folder; else a repository's top folder."""
    if "/" in project:
        return "git remote"
    return "folder" if project == (cwd.rstrip("/").rsplit("/", 1)[-1] or cwd) else "git root"
