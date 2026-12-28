"""What sessions need from outside: their stores, agent plugins and sources. What only some of them do is a
Protocol of its own, checked with isinstance: a plugin implements a Protocol whole; one it can do only part of
is two Protocols. Who implements which is listed in `conformance.py`."""

from __future__ import annotations

import builtins
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import TYPE_CHECKING, Protocol, runtime_checkable

from muxtower.terminal.models import ImageInput
from muxtower.terminal.ports import PaneRef

if TYPE_CHECKING:
    from muxtower.agents.account_models import AccountBinding
    from muxtower.infra.bus import EventBus
    from muxtower.runtimes.models import AgentState
    from muxtower.sessions.claude_processes import ClaudeProcess
    from muxtower.sessions.models import Conversation, Session
    from muxtower.sessions.naming import AgentName
    from muxtower.sessions.turn_end import TurnEnd


class SessionSource(StrEnum):
    LAUNCHED = "launched"  # started by muxtower on its own tmux socket
    ADOPTED = "adopted"  # an agent found running in some other tmux session
    REMOTE_CONTROL = "remote_control"  # a Claude Code Remote Control session, reached through Anthropic
    CODEX = "codex"  # a Codex thread muxtower runs headless, in its own Codex app-server
    CODEX_SHARED = "codex_shared"  # a thread of the Codex app-server shared by this machine's Codex clients


@dataclass
class SessionRecord:
    id: str
    name: str
    runtime: str
    cwd: str
    source: SessionSource
    pane: PaneRef
    tmux_session: str
    hook_token_hash: str | None
    auto_approve: bool
    created_at: datetime
    named: bool = False  # renamed in muxtower (or started with a name by an agent): `sessions/naming.py`
    named_at: datetime | None = None  # when muxtower named it (at launch, or renamed)
    agent_name: str | None = None  # the name a person gave it on the agent's side, as last seen (`naming.py`)
    agent_name_at: datetime | None = None  # when muxtower saw that name change to it (None: not known)
    launch_args: list[str] | None = None  # the agent's options it was started with (no prompt): to start it again
    agent_id: str | None = None  # the agent's own id for its conversation (Claude Code's session, Codex's thread)
    server_id: str | None = None  # the tmux server it ran in (`TmuxPort.server_id`)
    account: AccountBinding | None = None
    launch_home: str | None = None
    sleeping: bool = False  # intentionally stopped: a message to it, the owner's or a teammate's, resumes it
    interrupted_at: datetime | None = None  # its machine restarted under it: kept to be resumed (`recovery/`)
    last_active_at: datetime | None = None  # last real activity: preserved across daemon restarts and recovery
    interrupted_busy: bool = False  # actively busy when interrupted: auto-recovery continues its work once ready
    # When its own transcript first held a message to its agent, written after it started: its agent got past its
    # trust dialog (`teamtrust/conversed.py`). Written only by `note_conversed`.
    conversed_at: datetime | None = None
    fork_of: str | None = None  # parent muxtower session id when created via Fork (`sessions/fork.py`)
    fork_source_id: str | None = None  # original conversation, never the fork pane’s own transcript
    # Seeded on insert, then advanced only by observed activity, never by an upsert of stale metadata.
    activity_at: datetime | None = None


class SessionRepository(Protocol):
    def list(self) -> list[SessionRecord]: ...
    def get(self, session_id: str) -> SessionRecord | None: ...
    def upsert(self, record: SessionRecord) -> None: ...
    def delete(self, session_id: str) -> None: ...
    def save_hook_state(self, session_id: str, state: str | None, at: datetime | None = None) -> None: ...
    def screen_activity(self, session_id: str, at: datetime) -> None: ...
    def load_hook_state(self, session_id: str) -> str | None: ...
    def note_remote_ids(self, session_id: str, remote_ids: Iterable[str]) -> None: ...
    def remote_ids(self) -> dict[str, str]: ...
    def note_agent_ids(self, session_id: str, agent_ids: Iterable[str]) -> None: ...
    def note_conversed(self, session_id: str, at: datetime) -> None: ...
    def note_activity(self, session_id: str, at: datetime) -> None: ...
    def set_interrupted_busy(self, session_id: str, busy: bool) -> None: ...
    def agent_ids(self) -> dict[str, str]: ...
    def agent_ids_of(self, session_id: str) -> builtins.list[str]: ...


@dataclass(frozen=True)
class ArchiveRecord:
    session_id: str
    remote_id: str | None
    session: str  # the last view, JSON
    transcript: str | None
    items: str | None  # conversation items, JSON, when there is no transcript
    archived_at: datetime
    # What starts it again (`recovery/`), JSON: its launch options, the agent's id, how it was named. None:
    # archived before this was kept, or never run by muxtower here.
    relaunch: str | None = None


class ArchiveRepository(Protocol):
    def list(self) -> list[ArchiveRecord]: ...
    def add(self, record: ArchiveRecord, replace: bool = True) -> bool: ...
    def delete(self, session_id: str) -> None: ...
    # Started again, not yet proven (`recovery/service.py`).
    def take_out(self, session_id: str, started_at: datetime) -> None: ...
    def hold(self, session_id: str, started_at: datetime) -> None: ...
    def holds(self) -> dict[str, tuple[ArchiveRecord | None, datetime]]: ...
    def release(self, session_id: str) -> None: ...


class ClaudeProcessPort(Protocol):
    def remote_id(self, pane_pid: int, screen: str = "") -> str | None:
        """The controller session of the agent running in this pane (Claude Code's Remote Control, a Codex
        thread of the shared app-server), if it has one."""
        ...

    def running(self) -> dict[str, ClaudeProcess]:
        """Claude Code processes on this machine with Remote Control on, by remote session id."""
        ...

    def transcript(self, pane_pid: int, screen: str = "") -> str | None:
        """The transcript file of the agent session running in this pane, if any. `screen` is what the pane
        shows, for an agent that has to be told from its neighbours by what was said in it."""
        ...

    def name(self, pane_pid: int, screen: str = "") -> str | None:
        """The name the agent session running in this pane goes by (/rename, or its own), if any."""
        ...


@runtime_checkable
class PaneThreads(Protocol):
    """Standalone transcripts open in the pane and whether an attachment is open too."""

    def main_hint(self, home: str, path: str) -> str | None:
        """Check a hook path against its launch home and the file version read for the pane."""
        ...

    def open_threads(self, pane_pid: int) -> tuple[tuple[str, ...], bool]: ...

    def only_root(self, pane_pid: int, thread: str) -> bool | None:
        """True: `thread`'s complete rollout is open and no other transcript file of the account. False: it is, beside
        other complete standalone rollouts only. None: not open, or beside a file that is incomplete or not a root.
        Nothing read before the call counts."""
        ...


@runtime_checkable
class PaneAgentLookup(Protocol):
    """More about the agent in a pane, from an agent plugin that knows it (Claude Code's)."""

    def name_origin(self, pane_pid: int, screen: str = "") -> AgentName | None:
        """Where the name it goes by came from."""
        ...

    def moved(self, pane_pid: int, screen: str = "") -> bool:
        """Whether it moved its conversation to a process of its own (Claude Code's background)."""
        ...

    def former_remote_ids(self, pane_pid: int) -> list[str]:
        """Remote Control sessions its conversation ran before."""
        ...


@runtime_checkable
class GoalLookup(Protocol):
    def goal_for(self, transcript: str) -> str | None: ...


@runtime_checkable
class TranscriptLookup(Protocol):
    """A transcript found by conversation id, including agents without remote bridges."""

    def transcript_for(self, agent_id: str) -> str | None: ...


@runtime_checkable
class ScopedProcesses(ClaudeProcessPort, TranscriptLookup, Protocol):
    """Only consulted for the declaring runtime, never for a global id or pane lookup."""

    runtime: str

    def matches_home(self, launch_home: str | None) -> bool: ...
    def accepts_hint(self, pane_pid: int) -> bool | None:
        """True accepts a valid hook, False supersedes it, None defers until a complete sample."""
        ...


@runtime_checkable
class ConversationLookup(TranscriptLookup, Protocol):
    """Conversations found by id in the files an agent keeps on this machine, its process gone or not."""

    def stamp(self) -> object:
        """What changes when what is known of those files may have."""
        ...

    def agent_for_remote(self, remote_id: str) -> str | None: ...
    def conversation_of(self, remote_id: str) -> tuple[str, str] | None:
        """A Remote Control session's conversation id and folder."""
        ...

    def holder(self, agent_id: str) -> str | None:
        """How the live process that has this conversation open was started."""
        ...

    def ended_bridges(self) -> dict[str, str]: ...
    def carries(self, transcript: str, first: str) -> bool:
        """Whether a transcript is written for the conversation that starts with message `first`."""
        ...


@runtime_checkable
class HeadlessStarter(Protocol):
    """A source that also starts sessions of one runtime without a terminal, where `headless` says so."""

    runtime: str
    headless: bool

    def start(self, cwd: str, name: str | None, *, model: str | None = None, effort: str | None = None) -> Session: ...


class SessionSourcePort(Protocol):
    """Sessions muxtower reaches other than through local tmux (e.g. Remote Control). A source owns
    the ids it lists, keeps its own cache fresh, and does the actions its sessions' capabilities offer."""

    @property
    def runtime(self) -> str | None:
        """The runtime its sessions run (`Session.runtime`): their account and label follow its spec. None:
        several (a node's sessions, each saying its own)."""
        ...

    def owns(self, session_id: str) -> bool: ...
    def views(self) -> list[Session]: ...
    def get(self, session_id: str) -> Session: ...
    def conversation(self, session_id: str, after: int, limit: int) -> Conversation: ...
    def approve(
        self, session_id: str, option: str | None, answers: list[list[str]] | None = None, expected: str | None = None
    ) -> tuple[AgentState, str]:
        """`expected`: the request the owner saw (`PendingAction.request_id`); a source that holds its own requests
        answers only that one (else Conflict), one that does not may ignore it."""

    def deny(self, session_id: str, expected: str | None = None) -> AgentState: ...
    def send_text(self, session_id: str, text: str, images: list[ImageInput] | None = None) -> None: ...
    def send_key(self, session_id: str, key: str) -> None: ...
    def mark_read(self, session_id: str) -> None: ...
    def archive(self, session_id: str) -> None:
        """Ends the session on its source and archives it there (gone from its lists)."""
        ...

    def detect_folder(self, session_id: str) -> str | None:
        """The folder the session's whole history names, if any (slow: reads all of it)."""
        ...


class LoopedSource(SessionSourcePort, Protocol):
    """A source that keeps itself fresh in a loop of its own (`app.py` runs it): the agent's app-server
    sources (`builders.py` build_sources)."""

    loop_name: str  # its loop's task, as the logs name it
    shared: bool  # its sessions are threads of its runtime's own shared app-server (the pane plugin drives them)

    async def run_loop(self, bus: EventBus) -> None: ...
    def close(self) -> None: ...


@runtime_checkable
class PaneInputSource(Protocol):
    """A source whose sessions run in a terminal pane elsewhere (a node's), and that acts on the agent's input
    there, after reading its screen again."""

    def accept_suggestion(self, session_id: str, text: str) -> None: ...
    def send_now(self, session_id: str) -> None: ...
    def resolve_unsent(self, session_id: str, unsent_id: str, *, send: bool) -> None: ...


@runtime_checkable
class FreshStarting(Protocol):
    """A source whose sessions start fresh where they run (a node's daemon: `sessions/fresh_start.py`)."""

    def fresh_start(self, session_id: str, message: str, check_only: bool) -> str:
        """The handover as it is (or would be) sent, `{role}` already filled in; Conflict when it cannot now."""
        ...


@runtime_checkable
class Interruptible(Protocol):
    """A source that stops what one of its sessions is doing in its own way (an API call, not a key)."""

    def interrupt(self, session_id: str) -> AgentState:
        """Stops its turn, if one runs; its state when asked (idempotent: nothing running sends nothing)."""
        ...


@runtime_checkable
class TurnEndSource(Protocol):
    """A source whose log records turn ends (Remote Control's `result`): how a session's last turn ended."""

    def turn_end(self, session_id: str) -> TurnEnd | None: ...


@runtime_checkable
class InlineMediaSource(Protocol):
    """A source that reads an image inside a tool's result again from its own log."""

    def inline(self, session_id: str, seq: int, index: int) -> str: ...


@runtime_checkable
class RetitlingSource(Protocol):
    """A source whose sessions can be given a title where they are listed (claude.ai)."""

    def rename(self, session_id: str, title: str) -> None: ...
