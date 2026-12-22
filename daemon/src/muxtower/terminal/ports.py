from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Protocol


@dataclass(frozen=True)
class PaneInfo:
    socket: str
    pane_id: str
    session_name: str
    command: str
    cwd: str
    pid: int = 0  # the pane's process; with pane_id it identifies a pane across tmux server restarts
    server: str = ""  # the tmux server's socket path: two socket names can lead to the same server
    activity: int = 0  # when the window last had output (epoch seconds), 0 if unknown
    alternate: bool = False  # a full-screen program draws on the alternate screen: tmux keeps no scrollback
    attached: bool = False  # a terminal is attached to its tmux session
    server_id: str = ""  # tmux pid and start time, sampled with the pane
    session_id: str = ""  # muxtower launch mark, empty for an unmarked pane
    remain: str = ""  # remain-on-exit as reported by tmux
    dead: bool = False  # the pane's command exited while `remain-on-exit` kept the pane
    dead_status: int | None = None  # exit code when `dead` and the process exited normally
    dead_signal: int | None = None  # terminating signal (e.g. 9 for OOM SIGKILL) when `dead`


@dataclass(frozen=True)
class LaunchMarks:
    """What muxtower left on a pane it started: its tmux session's environment (`MUXTOWER_*` only, never
    logged: it holds the session's hook token) and the command it was started with. A pane is known as
    muxtower's by these, never by its current command (Claude Code's is its version on macOS)."""

    session_name: str
    start_command: str
    env: dict[str, str]
    created: float = 0.0  # when its tmux session was made (epoch seconds), 0 if unknown


@dataclass(frozen=True)
class Proc:
    """One process, as it was: its pid and its start time, which tell it from a later one given that pid; its
    parent's pid (0: not known) and the names it runs as (its executable's and its argv[0]'s, without folders)."""

    pid: int
    started: float
    parent: int = 0
    names: tuple[str, ...] = ()


class ProcessReaper(Protocol):
    """Ends processes a closed pane left running (`sessions/stopping.py`; `infra/reaper.py`)."""

    def family(self, pid: int) -> list[Proc]:
        """The process and those it started, parents first, each with its start time, parent and names; one
        whose start cannot be read is left out, since it could not be told from a later process given its pid."""
        ...

    def running(self, proc: Proc) -> bool:
        """It still runs, and it is the same process: same pid, same start time."""
        ...

    def signal(self, pid: int, signal: int) -> None: ...


@dataclass(frozen=True)
class PaneRef:
    """Where a session's pane lives: a tmux server (socket name, "default" = the user's own) + pane id."""

    socket: str
    pane_id: str
    # Only on the new-session result, while checking its startup. A reference is still socket + pane id.
    launch_identity: tuple[str, int, str] | None = field(default=None, compare=False, repr=False)


class TmuxPort(Protocol):
    def new_session(
        self,
        socket: str,
        name: str,
        cwd: str,
        argv: list[str],
        env: dict[str, str],
        cols: int,
        rows: int,
        launch_file: Path | None = None,
    ) -> PaneRef:
        """`env` goes on tmux's command line (`-e`), so it holds nothing secret; secrets are in `launch_file`
        (`sessions/launch_files.py`), which the pane's wrapper reads before it execs `argv`."""
        ...

    def agent_env(self, pane: PaneRef, names: tuple[str, ...]) -> dict[str, str]:
        """Those of `names` the pane's process was started with (its own environment, not tmux's), for a pane
        on this machine; empty when it cannot be read. Never more than the names asked for."""
        ...

    def started(self, pane: PaneRef) -> str | None:
        """None once a new pane's program has been running a moment; else its last lines (the pane closed)."""
        ...

    def installed(self) -> bool:
        """Whether tmux itself can be run (it is on the daemon's PATH)."""
        ...

    def finds(self, socket: str, binary: str) -> bool: ...
    def launch_env_matches(self, socket: str, expected: Mapping[str, str | None]) -> bool: ...
    def inherited(self, socket: str, name: str) -> str | None:
        """The value of `name` a new session of that server inherits (the server's global environment, or
        this daemon's when no server runs yet); None when it has none."""
        ...

    def server_id(self, socket: str) -> str | None:
        """Which tmux server runs on that socket (its pid and start time): another one after a restart.
        None when none answers there."""
        ...

    def list_panes(self, socket: str) -> list[PaneInfo]: ...
    def launch_marks(self, pane: PaneRef) -> LaunchMarks | None:
        """The pane asked for directly: None when it is no longer there (or has exited); else what muxtower
        left on it, if anything."""
        ...

    def capture(self, pane: PaneRef, ansi: bool = False, history: int = 0) -> str | None: ...
    def capture_box(self, pane: PaneRef) -> tuple[str, tuple[int, int] | None] | None:
        """The visible screen with its colours and, read in the same tmux call, the cursor (x, y: cells from the
        screen's left, its top line 0; None when tmux does not say). None when the pane is gone."""
        ...

    def send_text(self, pane: PaneRef, text: str) -> None: ...
    def paste(self, pane: PaneRef, text: str) -> None: ...
    def send_key(self, pane: PaneRef, key: str) -> None: ...
    def resize(self, pane: PaneRef, cols: int, rows: int) -> None: ...
    def release_size(self, pane: PaneRef) -> None: ...
    def pane_info(self, pane: PaneRef) -> PaneInfo | None:
        """The exact pane, asked directly, including its exit status when dead."""
        ...

    def discard_dead(self, pane: PaneInfo) -> None:
        """Remove only this same dead, marked pane, checked again by tmux."""
        ...

    def keep_failed(self, pane: PaneInfo) -> None:
        """Keep the pane on abnormal exit (`remain-on-exit failed`) so reconcile can tell crashes from /exit."""
        ...

    def kill_session(self, socket: str, name: str) -> None: ...
    def kill_pane(self, pane: PaneRef) -> None: ...


@dataclass(frozen=True)
class StoredTyped:
    """A message typed and not proved sent, as it is kept across a restart (`terminal/typed.py`): no text of it."""

    session_id: str
    socket: str
    pane_id: str
    digest: str
    lines: int | None
    chars: int | None
    images: int
    token: str | None
    id: str
    pushes: int
    known: bool
    unsent_at: datetime | None


class TypedStore(Protocol):
    def load(self) -> list[StoredTyped]: ...

    def save(self, row: StoredTyped) -> None: ...

    def drop(self, session_id: str) -> None: ...
