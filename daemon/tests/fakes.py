import json
import re
import stat
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path

from muxtower.terminal.ports import LaunchMarks, PaneInfo, PaneRef


@dataclass
class FakePane:
    info: PaneInfo
    argv: list[str]
    env: dict[str, str]  # what its process was started with: tmux's `-e` and what its wrapper exported
    tmux_env: dict[str, str] = field(default_factory=dict)  # what went on tmux's command line (`-e`)
    command: list[str] = field(default_factory=list)  # the pane's own command: the wrapper's argv, if any
    launch_file_mode: int | None = None  # the launch file's mode, as its wrapper found it
    process_env_readable: bool = True  # False: `agent_env` cannot read its process (no /proc)
    screen: str = ""
    ansi: str | None = None  # the screen with its colours, when a test gives one (else `screen`)
    cursor: tuple[int, int] | None = None  # tmux's cursor (x, y), when a test gives one
    sent: list[tuple[str, str]] = field(default_factory=list)  # ("text"|"key", value)
    exits_with: str | None = None  # what it says as it exits at once (`FakeTmux.exits_with`)


class FakeTmux:
    """In-memory TmuxPort: tests set `screen` on panes and read back what was sent."""

    def __init__(self) -> None:
        self.panes: dict[tuple[str, str], FakePane] = {}
        self._next = 0
        self.launch_environment: dict[str, str] | None = None
        self.inherited_env: dict[str, str] = {}  # what a new session of a running server inherits (`inherited`)
        self.daemon_env: dict[str, str] = {}  # what it inherits when no server runs: the daemon's own
        self.missing: set[str] = set()  # binaries not installed
        self.servers: dict[str, str | None] = {}  # socket -> server identity (`server_id`)
        self.exits_with: str | None = None  # the next session started exits at once, saying this
        self.unlisted: set[str] = set()  # pane ids left out of `list_panes` although they live (a bad listing)
        self.wrapper_runs = True  # False: a new pane dies before its wrapper reads the launch file
        self.kept_failed: list[PaneRef] = []  # panes on which `keep_failed` was called

    def add_pane(self, socket: str, session: str, command: str, cwd: str = "/tmp") -> FakePane:  # noqa: S108
        self._next += 1
        pane = FakePane(PaneInfo(socket, f"%{self._next}", session, command, cwd), [command], {})
        self.panes[(socket, pane.info.pane_id)] = pane
        return pane

    def pane(self, ref: PaneRef) -> FakePane:
        return self.panes[(ref.socket, ref.pane_id)]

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
        pane = self.add_pane(socket, name, argv[0], cwd)
        pane.argv, pane.tmux_env, pane.env = argv, dict(env), dict(env)
        pane.command = ["python", "secret_env.py", str(launch_file), "--", *argv] if launch_file else list(argv)
        if launch_file is not None and self.wrapper_runs:  # what `infra/secret_env.py` does, then execs argv
            pane.launch_file_mode = stat.S_IMODE(launch_file.stat().st_mode)
            pane.env.update(json.loads(launch_file.read_text()))
            launch_file.unlink()
        pane.exits_with, self.exits_with = self.exits_with, None
        return PaneRef(socket, pane.info.pane_id)

    def started(self, pane: PaneRef) -> str | None:
        said = self.pane(pane).exits_with
        if said is not None:
            del self.panes[(pane.socket, pane.pane_id)]
        return said

    def server_id(self, socket: str) -> str | None:
        """The fake server's identity: set `servers[socket]` (None: no server answers) to change it."""
        return self.servers.get(socket, "4242:1700000000")

    def installed(self) -> bool:
        return "tmux" not in self.missing

    def launch_env_matches(self, socket: str, expected: Mapping[str, str | None]) -> bool:
        return self.launch_environment is None or all(
            self.launch_environment.get(name) == value for name, value in expected.items()
        )

    def inherited(self, socket: str, name: str) -> str | None:
        return (self.daemon_env if self.server_id(socket) is None else self.inherited_env).get(name)

    def finds(self, socket: str, binary: str) -> bool:
        return binary not in self.missing

    def list_panes(self, socket: str) -> list[PaneInfo]:
        return [
            self._info(p) for (s, _), p in self.panes.items() if s == socket and p.info.pane_id not in self.unlisted
        ]

    def _info(self, found: FakePane) -> PaneInfo:
        return replace(
            found.info,
            server_id=self.server_id(found.info.socket) or "",
            session_id=found.tmux_env.get("MUXTOWER_SESSION_ID", ""),
        )

    def pane_info(self, pane: PaneRef) -> PaneInfo | None:
        found = self.panes.get((pane.socket, pane.pane_id))
        return self._info(found) if found else None

    def launch_marks(self, pane: PaneRef) -> LaunchMarks | None:
        found = self.panes.get((pane.socket, pane.pane_id))
        if found is None or found.info.dead:
            return None
        env = {k: v for k, v in found.tmux_env.items() if k.startswith("MUXTOWER_")}
        return LaunchMarks(found.info.session_name, " ".join(found.command or found.argv), env, 1700000000.0)

    def agent_env(self, pane: PaneRef, names: tuple[str, ...]) -> dict[str, str]:
        found = self.panes.get((pane.socket, pane.pane_id))
        if found is None or not found.process_env_readable:
            return {}
        return {name: found.env[name] for name in names if name in found.env}

    def capture(self, pane: PaneRef, ansi: bool = False, history: int = 0) -> str | None:
        found = self.panes.get((pane.socket, pane.pane_id))
        if found is None:
            return None
        return found.ansi if ansi and found.ansi is not None else found.screen

    def capture_box(self, pane: PaneRef) -> tuple[str, tuple[int, int] | None] | None:
        found = self.panes.get((pane.socket, pane.pane_id))
        if found is None:
            return None
        return (found.ansi if found.ansi is not None else found.screen), found.cursor

    def send_text(self, pane: PaneRef, text: str) -> None:
        self.pane(pane).sent.append(("text", text))

    def paste(self, pane: PaneRef, text: str) -> None:
        self.pane(pane).sent.append(("paste", text))

    def send_key(self, pane: PaneRef, key: str) -> None:
        self.pane(pane).sent.append(("key", key))

    def resize(self, pane: PaneRef, cols: int, rows: int) -> None:
        self.pane(pane).sent.append(("resize", f"{cols}x{rows}"))

    def release_size(self, pane: PaneRef) -> None:
        self.pane(pane).sent.append(("release", ""))

    def keep_failed(self, pane: PaneInfo) -> None:
        self.kept_failed.append(PaneRef(pane.socket, pane.pane_id))

    def discard_dead(self, pane: PaneInfo) -> None:
        ref = PaneRef(pane.socket, pane.pane_id)
        if pane.dead and self.pane_info(ref) == pane:
            self.kill_pane(ref)

    def die(self, pane: PaneRef, *, status: int | None = None, signal: int | None = None) -> None:
        """Mark a pane dead with the given exit status or signal (what `remain-on-exit failed` leaves behind)."""
        found = self.pane(pane)
        found.info = replace(found.info, dead=True, dead_status=status, dead_signal=signal)

    def kill_session(self, socket: str, name: str) -> None:
        for key, pane in list(self.panes.items()):
            if key[0] == socket and pane.info.session_name == name:
                del self.panes[key]

    def kill_pane(self, pane: PaneRef) -> None:
        self.panes.pop((pane.socket, pane.pane_id), None)


def mcp_config(argv: list[str]) -> Path:
    """The MCP config file a Claude Code command line gives: `--mcp-config=FILE` (muxtower's), or spaced."""
    given = next((a.removeprefix("--mcp-config=") for a in argv if a.startswith("--mcp-config=")), None)
    return Path(given if given is not None else argv[argv.index("--mcp-config") + 1])


def is_concierge(pane: FakePane) -> bool:
    """A pane started as the concierge: confined to muxtower's MCP server (its runtime's `confine_args`)."""
    return "--strict-mcp-config" in pane.argv


def mcp_bearer(pane: FakePane) -> str:
    """The token a Claude Code pane presents to muxtower's MCP server: its --mcp-config header, `${VAR}`s
    expanded from its environment as Claude Code does (the file itself holds no token)."""
    config = json.loads(mcp_config(pane.argv).read_text())
    header = str(config["mcpServers"]["muxtower"]["headers"]["Authorization"])
    return re.sub(r"\$\{(\w+)\}", lambda m: pane.env.get(m.group(1), m.group(0)), header).removeprefix("Bearer ")
