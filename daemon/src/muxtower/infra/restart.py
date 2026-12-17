"""Starting this daemon again on the code just installed, gracefully and as the same process.

`Restarter.request` asks the server to stop (uvicorn stops taking requests, closes WebSockets, runs the lifespan's
end: loops cancelled, sources closed, and, for a restart, the daemon's own children given 5 s and then stopped).
When the server has stopped, `muxtower serve` execs itself (`exec_self`) on the main thread: the same pid, so
systemd and launchd see no exit and stop nothing; tmux never was its child. If the graceful stop has not finished
WATCHDOG_SECONDS after it was asked, the watchdog execs anyway, logged at ERROR. An exec that fails exits 1, so a
service manager starts it again on the new code. muxtower sends no `sd_notify`: if it ever does (Type=notify,
WatchdogSec), the new process must say READY=1 again within the watchdog."""

import logging
import os
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path

logger = logging.getLogger("muxtower.restart")

WATCHDOG_SECONDS = 30.0  # uvicorn's graceful 10 s, the lifespan's end and the children's 7 s, with room
RESTARTED_ENV = "MUXTOWER_RESTARTED"  # set for the new process: it waits for its port to be free
CHILD_WAIT_SECONDS = 5.0
CHILD_GRACE_SECONDS = 2.0


def children(pid: int | None = None) -> list[int]:
    """This process's direct children (Linux: /proc; elsewhere `pgrep -P`)."""
    pid = pid or os.getpid()
    tasks = Path(f"/proc/{pid}/task")
    if tasks.is_dir():
        found: set[int] = set()
        for task in tasks.iterdir():
            try:
                found.update(int(c) for c in (task / "children").read_text().split())
            except (OSError, ValueError):
                continue
        return sorted(found)
    try:
        done = subprocess.run(["pgrep", "-P", str(pid)], capture_output=True, text=True, timeout=5, check=False)  # noqa: S603, S607 - a fixed argv
    except (OSError, subprocess.SubprocessError):
        return []
    return sorted(int(p) for p in done.stdout.split() if p.isdigit())


def _name(pid: int) -> str:
    try:
        return Path(f"/proc/{pid}/comm").read_text().strip()
    except OSError:
        return str(pid)


def _reap(pid: int) -> None:
    try:
        os.waitpid(pid, os.WNOHANG)
    except ChildProcessError:
        pass


def sweep_children(
    listed: Callable[[], list[int]] = children,
    kill: Callable[[int, int], None] = os.kill,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> list[int]:
    """Before an exec: the daemon's own subprocesses (summaries, version and login checks) are waited for a
    moment, then stopped, so none is left behind unknown to the new process. Those it stopped, by pid."""
    deadline = clock() + CHILD_WAIT_SECONDS
    while listed() and clock() < deadline:
        sleep(0.2)
    left = listed()
    for pid in left:
        logger.info("stopping %s before the restart", _name(pid))  # its program's name, never its arguments
        try:
            kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            continue
    if left:
        deadline = clock() + CHILD_GRACE_SECONDS
        while set(listed()) & set(left) and clock() < deadline:
            for pid in left:
                _reap(pid)
            sleep(0.1)
        for pid in set(listed()) & set(left):
            try:
                kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                continue
            _reap(pid)
    return left


def self_command(argv: list[str] | None = None, python: str | None = None) -> list[str]:
    """How this daemon starts itself again, as it was started: by its console script (`bin/muxtower`, which pipx
    and uv keep at the same path across an install) when that is what started it and it is still there, so tools
    and owners find it by its name (a process named "muxtower", not "python"); else `python -m muxtower`. Its
    arguments as they were."""
    argv = sys.argv if argv is None else argv
    python = python or sys.executable
    script = os.path.abspath(argv[0]) if argv and argv[0] else ""
    if _console_script(script):
        return [script, *argv[1:]]
    return [python, "-m", "muxtower", *argv[1:]]


def _console_script(path: str) -> bool:
    """An executable script with a `#!` line, not a Python file (`-m` gives argv[0] as `…/__main__.py`)."""
    if not path or path.endswith(".py") or not os.path.isfile(path) or not os.access(path, os.X_OK):
        return False
    try:
        with open(path, "rb") as f:
            return f.read(2) == b"#!"
    except OSError:
        return False


def exec_self(main_thread: bool = True) -> None:
    """`muxtower serve …` again, as it was started (`self_command`). Never returns: an exec that fails exits 1."""
    argv = self_command()
    if main_thread:
        for name in ("SIGTERM", "SIGINT", "SIGCHLD"):  # SIG_IGN would survive the exec
            if hasattr(signal, name):
                signal.signal(getattr(signal, name), signal.SIG_DFL)
    else:  # only the main thread may change them: say which stay ignored
        for name in ("SIGTERM", "SIGINT", "SIGCHLD"):
            if hasattr(signal, name) and signal.getsignal(getattr(signal, name)) == signal.SIG_IGN:
                logger.error("%s stays ignored across the restart", name)
    if hasattr(signal, "pthread_sigmask"):
        signal.pthread_sigmask(signal.SIG_SETMASK, set())
    logger.info("restarting on the new version")
    logging.shutdown()
    sys.stdout.flush()
    sys.stderr.flush()
    try:
        os.execve(argv[0], argv, {**os.environ, RESTARTED_ENV: "1"})  # noqa: S606 - ourselves
    except OSError as exc:
        print(f"muxtower: could not start again: {exc}", file=sys.stderr, flush=True)
    os._exit(1)


class Restarter:
    """What the update asks for once the new version is installed and checked."""

    def __init__(self, exec_: Callable[[bool], None] = exec_self, watchdog: float = WATCHDOG_SECONDS) -> None:
        self.requested = threading.Event()
        self.exec = exec_
        self.watchdog = watchdog
        self._stop: Callable[[], None] | None = None
        self._done = threading.Event()  # the exec has begun (from the main thread or the watchdog)

    def bind(self, stop: Callable[[], None]) -> None:
        """`muxtower serve` says how to stop its server."""
        self._stop = stop

    def request(self) -> None:
        self.requested.set()
        if self._stop is None:  # no server of ours to stop (tests, an embedded app): nothing to restart
            logger.error("a restart was asked for, but this daemon was not started by `muxtower serve`")
            return
        self._stop()
        timer = threading.Timer(self.watchdog, self._overdue)
        timer.daemon = True
        timer.start()

    def _overdue(self) -> None:
        if self._done.is_set():
            return
        logger.error("the graceful stop did not finish within %d s: restarting anyway", int(self.watchdog))
        self._done.set()
        self.exec(False)

    def after_serve(self) -> None:
        """`muxtower serve`, once its server has stopped: the exec, when one was asked for."""
        if self.requested.is_set() and not self._done.is_set():
            self._done.set()
            self.exec(True)


def wait_for_port(host: str, port: int, seconds: float = 10.0) -> None:
    """The new process: the old one's socket may take a moment to be free."""
    import socket

    deadline = time.monotonic() + seconds
    while True:
        with socket.socket(socket.AF_INET6 if ":" in host else socket.AF_INET) as probe:
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                probe.bind((host, port))
                return
            except OSError:
                if time.monotonic() > deadline:
                    return  # uvicorn says why
        time.sleep(0.25)
