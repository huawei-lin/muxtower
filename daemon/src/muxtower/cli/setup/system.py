"""The service managers `muxtower setup` calls (systemctl, loginctl, launchctl), behind one port so tests fake them.

The real adapter runs only the argument lists `allowed` names: these subcommands, this user, muxtower's own unit,
label or plist. Anything else raises before a process starts, so a mistake in setup can never run another command,
another unit's or another user's, or sudo."""

import getpass
import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

UNIT = "muxtower.service"
LABEL = "dev.muxtower.daemon"
PLIST = f"{LABEL}.plist"
SECONDS = 10.0


@dataclass(frozen=True)
class Ran:
    returncode: int
    stdout: str = ""
    stderr: str = ""

    @property
    def ok(self) -> bool:
        return self.returncode == 0


class System(Protocol):
    def run(self, argv: list[str]) -> Ran: ...

    def which(self, name: str) -> str | None: ...

    def uid(self) -> int: ...

    def user(self) -> str: ...


SYSTEMCTL_BARE = {"show-environment", "daemon-reload"}
SYSTEMCTL_UNIT = {"enable", "disable", "start", "stop", "is-active", "is-enabled"}


def allowed(argv: list[str], user: str, uid: int) -> bool:
    """Whether setup may run `argv` (see the module's doc)."""
    if not argv:
        return False
    tool, rest = argv[0], argv[1:]
    if tool == "systemctl":
        if rest[:1] != ["--user"] or len(rest) < 2:
            return False
        sub, args = rest[1], rest[2:]
        if sub in SYSTEMCTL_BARE:
            return args == []
        if sub in SYSTEMCTL_UNIT:
            return args == [UNIT]
        if sub == "show":
            return args[:1] == [UNIT] and all(a.startswith("--property=") or a == "--value" for a in args[1:])
        return False
    if tool == "loginctl":
        return rest in (["show-user", user, "--property=Linger", "--value"], ["--no-ask-password", "enable-linger"])
    if tool == "launchctl":
        domain = f"gui/{uid}"
        if len(rest) == 2 and rest[0] in ("print", "bootout", "kickstart"):
            return rest[1] == f"{domain}/{LABEL}"
        if len(rest) == 3 and rest[0] == "bootstrap":
            return rest[1] == domain and Path(rest[2]).name == PLIST
        return False
    return False


class RealSystem:
    def run(self, argv: list[str]) -> Ran:
        if not allowed(argv, self.user(), self.uid()):
            raise ValueError(f"muxtower setup does not run {argv[:3]}")
        binary = shutil.which(argv[0]) or argv[0]
        env = {**os.environ, "LC_ALL": "C"}
        try:
            done = subprocess.run(  # noqa: S603 - an allowed, fixed argument list (`allowed`)
                [binary, *argv[1:]], capture_output=True, text=True, timeout=SECONDS, env=env, check=False
            )
        except (OSError, subprocess.SubprocessError) as exc:
            return Ran(127, "", str(exc))
        return Ran(done.returncode, done.stdout, done.stderr)

    def which(self, name: str) -> str | None:
        return shutil.which(name)

    def uid(self) -> int:
        return os.getuid()

    def user(self) -> str:
        return getpass.getuser()
