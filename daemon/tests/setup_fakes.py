"""Fakes for `muxtower setup`'s tests: a service manager that records every argument list and answers from a
script, a terminal of scripted answers, a daemon that answers or not. Made-up machine: user ada (uid 501) on
build-box, muxtower installed with pipx under /home/ada."""

import subprocess
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from muxtower.cli.client import LocalDaemon
from muxtower.cli.setup.steps import Context
from muxtower.cli.setup.system import Ran, allowed
from muxtower.config import Settings, load_settings

USER, UID = "ada", 501


@pytest.fixture
def no_subprocess(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """A seam setup's code missed fails the test instead of running a program on this machine."""

    def refuse(*args: object, **kwargs: object) -> None:
        raise AssertionError(f"a setup test started a process: {args[:1]}")

    monkeypatch.setattr(subprocess, "run", refuse)
    monkeypatch.setattr(subprocess, "Popen", refuse)
    monkeypatch.setattr("muxtower.cli.setup.connection.find_tailscale", lambda: None)
    yield


class FakeSystem:
    """Answers each call from `answers` (the first key that the joined argument list starts with), else exit 0 and
    no output; refuses, as the real one does, any list `allowed` does not name."""

    def __init__(self, answers: dict[str, Ran] | None = None, binaries: set[str] | None = None) -> None:
        self.answers = answers or {}
        self.effects: dict[str, Callable[[], None]] = {}  # done when a call starts so (a started service answers)
        self.binaries = binaries if binaries is not None else {"tmux", "claude"}
        self.calls: list[list[str]] = []

    def run(self, argv: list[str]) -> Ran:
        assert allowed(argv, USER, UID), f"setup ran an argument list the real system refuses: {argv}"
        self.calls.append(argv)
        joined = " ".join(argv)
        for start, effect in self.effects.items():
            if joined.startswith(start):
                effect()
        for start, ran in self.answers.items():
            if joined.startswith(start):
                return ran
        return Ran(0)

    def which(self, name: str) -> str | None:
        return f"/usr/bin/{name}" if name in self.binaries else None

    def uid(self) -> int:
        return UID

    def user(self) -> str:
        return USER

    def ran(self, *words: str) -> bool:
        return any(" ".join(call).startswith(" ".join(words)) for call in self.calls)


class FakeDaemon(LocalDaemon):
    def __init__(self, settings: Settings, up: bool = False, replies: dict[str, Any] | None = None) -> None:
        super().__init__(settings)
        self.up = up
        self.replies = replies or {"GET /v1/devices": [], "GET /v1/hub": {"url": None}}
        self.requests: list[tuple[str, str]] = []
        self.started = 0

    def running(self) -> bool:
        return self.up

    def ensure_running(self, inside: bool | None = None) -> None:
        if not self.up:
            self.started += 1
            self.up = True

    def request(self, method: str, path: str, body: Any = None, timeout: float = 10.0, as_session: bool = False) -> Any:
        self.requests.append((method, path))
        reply = self.replies.get(f"{method} {path}")
        return reply() if callable(reply) else reply


class Machine:
    """A made-up home folder with its config and state, a fake system, scripted answers."""

    def __init__(self, tmp: Path, platform: str = "linux", answers: list[str] | None = None) -> None:
        self.home = tmp / "home" / USER
        self.home.mkdir(parents=True)
        self.config = self.home / ".config" / "muxtower" / "config.toml"
        self.state = self.home / ".local" / "state" / "muxtower"
        self.platform = platform
        self.answers = list(answers or [])
        self.asked: list[str] = []
        self.said: list[str] = []
        self.system = FakeSystem()
        self.daemon = FakeDaemon(self.settings())
        prefix = self.home / ".local" / "share" / "pipx" / "venvs" / "muxtower"
        self.prefix = str(prefix)
        self.module_file = str(prefix / "lib" / "python3.12" / "site-packages" / "muxtower" / "__init__.py")
        self.python = str(prefix / "bin" / "python")
        self.env: dict[str, str] = {"PATH": f"{self.home}/.local/bin:/usr/bin:/bin", "HOME": str(self.home)}
        self.inside_claude = False
        self.ticks = 0.0

    def settings(self) -> Settings:
        return load_settings(config_file=self.config, env={}, overrides={"port": 8731, "state_dir": self.state})

    def ask(self, prompt: str) -> str:
        self.asked.append(prompt)
        if not self.answers:
            raise EOFError
        return self.answers.pop(0)

    def clock(self) -> float:
        return self.ticks

    def sleep(self, seconds: float) -> None:
        self.ticks += seconds

    def context(self, **changes: Any) -> Context:
        values: dict[str, Any] = {
            "daemon": self.daemon,
            "load": self.settings,
            "system": self.system,
            "ask": self.ask,
            "out": self.said.append,
            "platform": self.platform,
            "env": self.env,
            "home": self.home,
            "now": lambda: datetime(2026, 3, 4, 5, 6, 7, tzinfo=UTC),
            "clock": self.clock,
            "sleep": self.sleep,
            "python": self.python,
            "prefix": self.prefix,
            "module_file": self.module_file,
            "inside_claude": self.inside_claude,
            "temp_dir": "/no-such-temp",
        }
        return Context(**(values | changes))

    def text(self) -> str:
        return "\n".join(self.said)


Answer = Callable[[str], str]
