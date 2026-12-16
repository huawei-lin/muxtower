from collections.abc import Mapping
from dataclasses import dataclass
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
class PaneRef:
    """Where a session's pane lives: a tmux server (socket name, "default" = the user's own) + pane id."""

    socket: str
    pane_id: str


class TmuxPort(Protocol):
    def new_session(
        self, socket: str, name: str, cwd: str, argv: list[str], env: dict[str, str], cols: int, rows: int
    ) -> PaneRef: ...
    def started(self, pane: PaneRef) -> str | None:
        """None once a new pane's program has been running a moment; else its last lines (the pane closed)."""
        ...

    def installed(self) -> bool:
        """Whether tmux itself can be run (it is on the daemon's PATH)."""
        ...

    def finds(self, socket: str, binary: str) -> bool: ...
    def launch_env_matches(self, socket: str, expected: Mapping[str, str | None]) -> bool: ...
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
    def send_text(self, pane: PaneRef, text: str) -> None: ...
    def paste(self, pane: PaneRef, text: str) -> None: ...
    def send_key(self, pane: PaneRef, key: str) -> None: ...
    def resize(self, pane: PaneRef, cols: int, rows: int) -> None: ...
    def release_size(self, pane: PaneRef) -> None: ...
    def keep_failed(self, pane: PaneRef) -> None:
        """Keep the pane on abnormal exit (`remain-on-exit failed`) so reconcile can tell crashes from /exit."""
        ...

    def kill_session(self, socket: str, name: str) -> None: ...
    def kill_pane(self, pane: PaneRef) -> None: ...
