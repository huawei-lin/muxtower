from collections.abc import Mapping
from dataclasses import dataclass, field, replace

from muxtower.terminal.ports import LaunchMarks, PaneInfo, PaneRef


@dataclass
class FakePane:
    info: PaneInfo
    argv: list[str]
    env: dict[str, str]
    screen: str = ""
    ansi: str | None = None  # the screen with its colours, when a test gives one (else `screen`)
    sent: list[tuple[str, str]] = field(default_factory=list)  # ("text"|"key", value)
    exits_with: str | None = None  # what it says as it exits at once (`FakeTmux.exits_with`)


class FakeTmux:
    """In-memory TmuxPort: tests set `screen` on panes and read back what was sent."""

    def __init__(self) -> None:
        self.panes: dict[tuple[str, str], FakePane] = {}
        self._next = 0
        self.launch_environment: dict[str, str] | None = None
        self.missing: set[str] = set()  # binaries not installed
        self.servers: dict[str, str | None] = {}  # socket -> server identity (`server_id`)
        self.exits_with: str | None = None  # the next session started exits at once, saying this
        self.unlisted: set[str] = set()  # pane ids left out of `list_panes` although they live (a bad listing)
        self.kept_failed: list[PaneRef] = []  # panes on which `keep_failed` was called

    def add_pane(self, socket: str, session: str, command: str, cwd: str = "/tmp") -> FakePane:  # noqa: S108
        self._next += 1
        pane = FakePane(PaneInfo(socket, f"%{self._next}", session, command, cwd), [command], {})
        self.panes[(socket, pane.info.pane_id)] = pane
        return pane

    def pane(self, ref: PaneRef) -> FakePane:
        return self.panes[(ref.socket, ref.pane_id)]

    def new_session(
        self, socket: str, name: str, cwd: str, argv: list[str], env: dict[str, str], cols: int, rows: int
    ) -> PaneRef:
        pane = self.add_pane(socket, name, argv[0], cwd)
        pane.argv, pane.env = argv, env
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

    def finds(self, socket: str, binary: str) -> bool:
        return binary not in self.missing

    def list_panes(self, socket: str) -> list[PaneInfo]:
        return [p.info for (s, _), p in self.panes.items() if s == socket and p.info.pane_id not in self.unlisted]

    def launch_marks(self, pane: PaneRef) -> LaunchMarks | None:
        found = self.panes.get((pane.socket, pane.pane_id))
        if found is None or found.info.dead:
            return None
        env = {k: v for k, v in found.env.items() if k.startswith("MUXTOWER_")}
        return LaunchMarks(found.info.session_name, " ".join(found.argv), env, 1700000000.0)

    def capture(self, pane: PaneRef, ansi: bool = False, history: int = 0) -> str | None:
        found = self.panes.get((pane.socket, pane.pane_id))
        if found is None:
            return None
        return found.ansi if ansi and found.ansi is not None else found.screen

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

    def keep_failed(self, pane: PaneRef) -> None:
        self.kept_failed.append(pane)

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
