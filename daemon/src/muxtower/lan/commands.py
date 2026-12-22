"""Running a system command and reading a system file for LAN mode, and how each can fail."""

import os
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Protocol

TIMEOUT = 3.0


class ScanError(Exception):
    """The interfaces could not be read: the caller fails closed."""


class CommandTimeout(ScanError):
    """The command gave no result in time."""


class CommandFailed(ScanError):
    """The command ran and exited with an error; `output` is what it printed (macOS `arp` exits 1 on no entry)."""

    def __init__(self, message: str, output: str = "") -> None:
        super().__init__(message)
        self.output = output


class Run(Protocol):
    def __call__(self, argv: list[str], stdin: str = "", /) -> str: ...


Read = Callable[[str], str]


def run_command(argv: list[str], stdin: str = "") -> str:
    env = {**os.environ, "LC_ALL": "C", "LANG": "C"}
    try:
        return subprocess.run(  # noqa: S603 - fixed argv, never a shell
            argv, input=stdin, capture_output=True, text=True, errors="replace", check=True, timeout=TIMEOUT, env=env
        ).stdout
    except subprocess.TimeoutExpired as exc:
        raise CommandTimeout(f"{argv[0]} timed out") from exc
    except subprocess.CalledProcessError as exc:
        raise CommandFailed(f"{argv[0]} failed with exit status {exc.returncode}", exc.stdout or "") from exc
    except (OSError, subprocess.SubprocessError) as exc:
        raise ScanError(f"cannot run {argv[0]}: {type(exc).__name__}") from exc


def read_file(path: str) -> str:
    try:
        return Path(path).read_text()
    except OSError as exc:
        raise ScanError(f"cannot read {path}") from exc
