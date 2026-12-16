"""The only code that runs tmux. Plain subprocess calls (argv lists, never a shell) with a timeout."""

import logging
import os
import shutil
import subprocess
import sys
import threading
import time
from collections.abc import Mapping
from pathlib import Path

from muxtower.terminal.ports import LaunchMarks, PaneInfo, PaneRef

logger = logging.getLogger("muxtower.tmux")

DEFAULT_SOCKET = "default"
TIMEOUT_SECONDS = 3.0
_FIELDS = (
    "#{pane_id}\t#{session_name}\t#{pane_current_command}\t#{pane_current_path}\t#{pane_pid}\t#{socket_path}"
    "\t#{window_activity}\t#{alternate_on}\t#{session_attached}\t#{pane_dead}\t#{pane_dead_status}\t#{pane_dead_signal}"
)
# What marks a process as running inside a Claude Code session (its id, its Remote Control bridge, "child
# session"). A daemon started from one inherits it, and so would a tmux server it starts: an agent launched
# there would take itself for that session's child (no transcript kept, the wrong bridge). Only these, not
# the owner's own settings (CLAUDE_CODE_USE_BEDROCK, CLAUDE_CONFIG_DIR…).
INSIDE_CLAUDE = frozenset({
    "CLAUDECODE", "CLAUDE_PID", "CLAUDE_EFFORT", "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_CHILD_SESSION",
    "CLAUDE_CODE_SESSION_ID", "CLAUDE_CODE_SESSION_ATTENDED", "CLAUDE_CODE_EXECPATH", "CLAUDE_CODE_VERSION",
    "CLAUDE_CODE_ENVIRONMENT_KIND", "CLAUDE_CODE_WORKER_EPOCH",
})  # fmt: skip
INSIDE_CLAUDE_PREFIXES = ("CLAUDE_CODE_BRIDGE_", "CLAUDE_CODE_MESSAGING_")


def inside_claude(name: str) -> bool:
    return name in INSIDE_CLAUDE or name.startswith(INSIDE_CLAUDE_PREFIXES)


def without_inside_claude(argv: list[str], names: set[str]) -> list[str]:
    """`argv` run with those of `names` that mark another Claude Code session unset."""
    unset = [arg for name in sorted(names) if inside_claude(name) for arg in ("-u", name)]
    return ["env", *unset, *argv] if unset else argv


# A daemon started from inside tmux inherits $TMUX, which would make plain `tmux` (the "default" socket)
# talk to that server instead of the user's default one.
_ENV = {k: v for k, v in os.environ.items() if k not in ("TMUX", "TMUX_PANE") and not inside_claude(k)}


class TmuxError(Exception):
    pass


class TmuxTimeout(TmuxError):
    """No answer in time: what was asked may still happen."""


def literal(arg: str) -> str:
    """An argument as tmux passes it on: tmux ends a command at any argument ending in ";" (dropping the ";"),
    and takes "\\;" there for a plain ";". So a prompt or typed text ending in ";" keeps it."""
    return arg[:-1] + "\\;" if arg.endswith(";") else arg


def own_scope(cgroup: Path = Path("/proc/self/cgroup")) -> list[str]:
    """What starts a command in a systemd scope of its own, when this daemon runs as a user service; else nothing.
    A tmux server it starts would live in the service's cgroup, and end with every session in it when the service
    stops or restarts."""
    try:
        groups = [line.split(":", 2)[-1] for line in cgroup.read_text().splitlines()]
    except OSError:  # no /proc: macOS
        return []
    if not any("/user@" in group and group.endswith(".service") for group in groups):
        return []
    found = shutil.which("systemd-run", path=_ENV.get("PATH"))
    said = "--description=tmux server of muxtower's sessions"  # else the whole command, its token too
    # OOMPolicy=continue: a child command OOM inside a session must not make systemd kill the whole tmux server.
    return (
        [found, "--user", "--scope", "--quiet", "--collect", "--property=OOMPolicy=continue", said, "--"]
        if found
        else []
    )


def _macos_foreground_server(socket: str) -> bool:
    """On macOS under MuxTowerAgent.app, keep a newly started managed tmux server in our process tree."""
    return sys.platform == "darwin" and socket != DEFAULT_SOCKET and os.environ.get("MUXTOWER_MACOS_AGENT") == "1"


STARTUP_SECONDS = 1.5  # an agent that exits within this of starting failed to start (`started`)


class TmuxCli:
    def __init__(self, binary: str = "tmux") -> None:
        self.binary = shutil.which(binary, path=_ENV.get("PATH")) or binary if os.sep not in binary else binary
        self._start_lock = threading.Lock()
        self._foreground_servers: list[subprocess.Popen[bytes]] = []

    def _base(self, socket: str) -> list[str]:
        return [self.binary] if socket == DEFAULT_SOCKET else [self.binary, "-L", socket]

    def _run(
        self, socket: str, *args: str, check: bool = True, stdin: str | None = None, within: list[str] | None = None
    ) -> subprocess.CompletedProcess[str]:
        try:
            result = subprocess.run(  # noqa: S603 - argv list, no shell
                [*(within or []), *self._base(socket), *args], capture_output=True, text=True,
                timeout=TIMEOUT_SECONDS, env=_ENV, input=stdin,
            )  # fmt: skip
        except subprocess.TimeoutExpired:
            # Never its own text, nor chained: it holds the whole command, a session's token and prompt in it, and
            # this one is answered to clients and logged.
            raise TmuxTimeout(f"tmux {args[0]}: no answer in {TIMEOUT_SECONDS:g} s") from None
        except OSError as exc:
            raise TmuxError(f"tmux {args[0]}: {exc}") from exc
        if check and result.returncode != 0:
            raise TmuxError(result.stderr.strip() or f"tmux {args[0]} failed")
        return result

    def new_session(
        self, socket: str, name: str, cwd: str, argv: list[str], env: dict[str, str], cols: int, rows: int
    ) -> PaneRef:
        env_args = [arg for key, value in env.items() for arg in ("-e", f"{key}={value}")]
        # A server already running keeps the environment it started with: whatever it has is unset too.
        shown = self._run(socket, "show-environment", "-g", check=False).stdout
        names = {line.lstrip("-").split("=", 1)[0] for line in shown.splitlines()} | set(os.environ)
        # Several command arguments make tmux exec them directly, without a shell. Its pane stays when what
        # runs in it ends, till `started` has seen it start (or read why not).
        command = [literal(arg) for arg in without_inside_claude(argv, names)]
        new = [
            "new-session", "-d", "-s", name, "-c", cwd, "-x", str(cols), "-y", str(rows),
            *[literal(arg) for arg in env_args], "-P", "-F", "#{pane_id}", "--", *command,
            ";", "set-option", "-w", "-t", f"={name}:", "remain-on-exit", "on",
        ]  # fmt: skip
        result = self._start_server(socket, new) if self.server_id(socket) is None else self._run(socket, *new)
        return PaneRef(socket=socket, pane_id=result.stdout.strip().splitlines()[0])

    def _ensure_foreground_server(self, socket: str) -> None:
        """Start `tmux -L <socket> -D` as a direct child so macOS TCC keeps the responsible-process chain."""
        with self._start_lock:
            self._foreground_servers = [p for p in self._foreground_servers if p.poll() is None]
            if self.server_id(socket) is not None:
                return
            try:
                proc = subprocess.Popen(  # noqa: S603 - argv list, no shell
                    [*self._base(socket), "-D"],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    env=_ENV,
                )
            except OSError as exc:
                logger.warning("could not start foreground tmux server on %s: %s", socket, exc)
                return
            self._foreground_servers.append(proc)
            deadline = time.monotonic() + TIMEOUT_SECONDS
            while time.monotonic() < deadline:
                if self.server_id(socket) is not None:
                    return
                if proc.poll() is not None:
                    return
                time.sleep(0.05)

    def _start_server(self, socket: str, new: list[str]) -> subprocess.CompletedProcess[str]:
        """A new session that starts its tmux server too: outside this daemon's service where systemd can."""
        if scope := own_scope():
            try:
                return self._run(socket, *new, within=scope)
            except TmuxTimeout:
                raise  # it may yet start: a second one would leave an agent running that no session knows
            except TmuxError as exc:
                if self.server_id(socket) is not None:
                    raise  # the server is up: tmux itself refused
                logger.warning("no systemd scope for the tmux server, it may end with this service: %s", exc)
        elif _macos_foreground_server(socket):
            self._ensure_foreground_server(socket)
        return self._run(socket, *new)

    def started(self, pane: PaneRef, seconds: float = STARTUP_SECONDS) -> str | None:
        """None once what runs in a new pane has run for `seconds`; else its last lines (what it said as it
        exited), and the pane is closed."""
        deadline = time.monotonic() + seconds
        while True:
            shown = self._run(pane.socket, "display-message", "-p", "-t", pane.pane_id, "#{pane_dead}", check=False)
            dead = shown.returncode != 0 or shown.stdout.strip() == "1"
            if dead or time.monotonic() >= deadline:
                break
            time.sleep(0.1)
        if not dead:
            kept = self._run(
                pane.socket, "set-option", "-w", "-t", pane.pane_id, "remain-on-exit", "failed", check=False
            )
            if kept.returncode != 0:  # tmux < 3.2 has only on/off
                self._run(pane.socket, "set-option", "-w", "-t", pane.pane_id, "remain-on-exit", "off", check=False)
            shown = self._run(pane.socket, "display-message", "-p", "-t", pane.pane_id, "#{pane_dead}", check=False)
            dead = shown.returncode != 0 or shown.stdout.strip() == "1"  # it ended just then
            if not dead:
                return None
        said = self._run(pane.socket, "capture-pane", "-p", "-S", "-200", "-t", pane.pane_id, check=False).stdout
        self.kill_pane(pane)
        lines = [line.rstrip() for line in said.splitlines() if line.strip() and not line.startswith("Pane is dead")]
        return "\n".join(lines[-8:]) or "it said nothing"

    def server_id(self, socket: str) -> str | None:
        shown = self._run(socket, "display-message", "-p", "#{pid}:#{start_time}", check=False)
        told = shown.stdout.strip() if shown.returncode == 0 else ""
        return told if ":" in told and told.split(":")[0].isdigit() else None

    def installed(self) -> bool:
        return shutil.which(self.binary, path=_ENV.get("PATH")) is not None

    def finds(self, socket: str, binary: str) -> bool:
        """Whether a new session of that server can run `binary`: tmux runs it on the PATH of the server's
        environment (the one this daemon starts it with, when no server runs yet)."""
        shown = self._run(socket, "show-environment", "-g", "PATH", check=False)
        path = shown.stdout.strip().partition("=")[2] if shown.returncode == 0 else _ENV.get("PATH")
        return shutil.which(binary, path=path or None) is not None

    def launch_env_matches(self, socket: str, expected: Mapping[str, str | None]) -> bool:
        # A new server inherits the client environment. An existing server can supply
        # its own values or take them from the client through update-environment.
        if any(_ENV.get(name) != value for name, value in expected.items()):
            return False
        try:
            shown = self._run(socket, "show-environment", "-g", check=False)
        except TmuxError:
            return False
        if shown.returncode != 0:
            return "no server running" in shown.stderr or "No such file or directory" in shown.stderr
        inherited = {}
        for line in shown.stdout.splitlines():
            name, sep, value = line.partition("=")
            if sep and name in expected:
                inherited[name] = value
        return all(inherited.get(name) == value for name, value in expected.items())

    def list_panes(self, socket: str) -> list[PaneInfo]:
        result = self._run(socket, "list-panes", "-a", "-F", _FIELDS, check=False)
        if result.returncode != 0:
            return []  # no server running on this socket
        panes = []
        for line in result.stdout.splitlines():
            parts = line.split("\t")
            if len(parts) == 12:
                pid = int(parts[4]) if parts[4].isdigit() else 0
                activity = int(parts[6]) if parts[6].isdigit() else 0
                alternate, attached = parts[7] == "1", parts[8] not in ("", "0")
                dead = parts[9] == "1"
                dead_status = int(parts[10]) if dead and parts[10].lstrip("-").isdigit() else None
                dead_signal = int(parts[11]) if dead and parts[11].lstrip("-").isdigit() else None
                pane_id, session, command, cwd, server = parts[0], parts[1], parts[2], parts[3], parts[5]
                info = PaneInfo(
                    socket, pane_id, session, command, cwd, pid, server, activity, alternate, attached,
                    dead, dead_status, dead_signal,
                )  # fmt: skip
                panes.append(info)
        return panes

    def launch_marks(self, pane: PaneRef) -> LaunchMarks | None:
        shown = self._run(
            pane.socket, "display-message", "-p", "-t", pane.pane_id,
            "#{pane_id}\t#{pane_dead}\t#{session_created}\t#{session_name}\t#{pane_start_command}", check=False,
        )  # fmt: skip
        parts = shown.stdout.rstrip("\n").split("\t", 4) if shown.returncode == 0 else []
        if len(parts) != 5 or parts[0] != pane.pane_id or parts[1] == "1":
            return None  # gone (tmux answers for another pane when the one asked for is not there)
        env = self._run(pane.socket, "show-environment", "-t", f"={parts[3]}", check=False)
        found = {}
        for line in env.stdout.splitlines() if env.returncode == 0 else []:
            name, eq, value = line.partition("=")
            if eq and name.startswith("MUXTOWER_"):
                found[name] = value
        created = float(parts[2]) if parts[2].isdigit() else 0.0
        return LaunchMarks(session_name=parts[3], start_command=parts[4], env=found, created=created)

    def capture(self, pane: PaneRef, ansi: bool = False, history: int = 0) -> str | None:
        """The pane's text (`ansi`: with its colors, for showing it). Plain text joins wrapped lines (-J),
        so screen rules see a sentence whole; shown text does not, since a pane made narrower (a phone
        fitting it) rewraps its history, and joined back those lines are wider than the pane."""
        args = ["capture-pane", "-p", "-t", pane.pane_id]
        args.append("-e" if ansi else "-J")
        if history:
            args += ["-S", f"-{history}"]
        result = self._run(pane.socket, *args, check=False)
        if result.returncode != 0:
            return None  # pane is gone
        return result.stdout.rstrip("\n")

    def send_text(self, pane: PaneRef, text: str) -> None:
        self._run(pane.socket, "send-keys", "-t", pane.pane_id, "-l", "--", literal(text))

    def paste(self, pane: PaneRef, text: str) -> None:
        """As a paste (bracketed, when the app asked for it): Claude Code takes a pasted image path for the
        image itself."""
        buffer = f"mxt-{pane.pane_id.lstrip('%')}"
        self._run(pane.socket, "load-buffer", "-b", buffer, "-", stdin=text)
        self._run(pane.socket, "paste-buffer", "-p", "-d", "-b", buffer, "-t", pane.pane_id)

    def send_key(self, pane: PaneRef, key: str) -> None:
        self._run(pane.socket, "send-keys", "-t", pane.pane_id, key)

    def resize(self, pane: PaneRef, cols: int, rows: int) -> None:
        """Size the *pane* to cols x rows. tmux sizes windows: the window gets the pane's size plus the
        room its other panes (a split) take, then the pane itself is set, since tmux spreads a window
        resize over all its panes."""
        sizes = self._run(
            pane.socket, "display-message", "-p", "-t", pane.pane_id,
            "#{window_width} #{window_height} #{pane_width} #{pane_height}",
        ).stdout.split()  # fmt: skip
        extra_cols, extra_rows = 0, 0
        if len(sizes) == 4 and all(v.isdigit() for v in sizes):
            window_w, window_h, pane_w, pane_h = map(int, sizes)
            if (pane_w, pane_h) == (cols, rows):
                return  # already: a resize-window would only make the agent draw it all again
            extra_cols, extra_rows = window_w - pane_w, window_h - pane_h
        width, height = str(cols + extra_cols), str(rows + extra_rows)
        self._run(pane.socket, "resize-window", "-t", pane.pane_id, "-x", width, "-y", height)
        if extra_cols or extra_rows:
            self._run(pane.socket, "resize-pane", "-t", pane.pane_id, "-x", str(cols), "-y", str(rows), check=False)

    def release_size(self, pane: PaneRef) -> None:
        """Undo resize(): `resize-window -x/-y` pins the window to a manual size, which would keep a
        laptop that attaches later at the phone's width. Fit the attached clients again, then unset it:
        in that order, since resize-window itself sets window-size to manual. With no client attached
        there is nothing to fit: tmux would fall back to its default 80x24 and the agent redraw that
        narrow for the next viewer. The last size stays, and the first client to attach gets its own."""
        attached = self._run(
            pane.socket, "display-message", "-p", "-t", pane.pane_id, "#{session_attached}", check=False
        ).stdout.strip()
        if attached not in ("", "0"):
            self._run(pane.socket, "resize-window", "-A", "-t", pane.pane_id, check=False)
        self._run(pane.socket, "set-option", "-w", "-u", "-t", pane.pane_id, "window-size", check=False)

    def keep_failed(self, pane: PaneRef) -> None:
        self._run(pane.socket, "set-option", "-w", "-t", pane.pane_id, "remain-on-exit", "failed", check=False)

    def kill_session(self, socket: str, name: str) -> None:
        self._run(socket, "kill-session", "-t", f"={name}", check=False)

    def kill_pane(self, pane: PaneRef) -> None:
        """Ends what runs in the pane (it gets a hangup) and closes it; an emptied window closes too."""
        self._run(pane.socket, "kill-pane", "-t", pane.pane_id, check=False)
