"""What `muxtower setup` writes for a service: a systemd user unit or a launchd agent, from the same few values.

Each runs `<python> -m muxtower serve` with the interpreter of this install by a path that outlives an upgrade.
Service managers start with a bare PATH, which misses brew's tmux and the agents in ~/.local/bin, so the file
carries the PATH of the terminal setup runs in (without an active virtualenv's bin) and the variables that say
where muxtower's config and state are. Nothing else: never a key or a token."""

import os
import plistlib
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field

from muxtower.cli.setup.system import LABEL

MARK = "# Written by `muxtower setup`, which updates or removes it. Edit by hand: remove this line first."
PLIST_MARK = "dev.muxtower.setup"  # a key launchd ignores: this plist is setup's own
PLIST_MARK_VALUE = "written by muxtower setup"
LOCATION = ("MUXTOWER_CONFIG", "MUXTOWER_STATE_DIR", "XDG_CONFIG_HOME", "XDG_STATE_HOME")


@dataclass(frozen=True)
class Carried:
    env: dict[str, str]
    dropped: list[str] = field(default_factory=list)  # PATH entries left out, and why


def carried(env: Mapping[str, str], exists: Callable[[str], bool] = os.path.isdir) -> Carried:
    """The variables a service file carries: PATH (folders that exist, each once, an active virtualenv's bin left
    out: it is this terminal's, not the service's) and the location variables that are set."""
    venv = env.get("VIRTUAL_ENV")
    venv_bin = os.path.join(venv, "bin") if venv else None
    kept: list[str] = []
    dropped: list[str] = []
    for entry in env.get("PATH", "").split(os.pathsep):
        if not entry or entry in kept:
            continue
        if venv_bin and os.path.normpath(entry) == os.path.normpath(venv_bin):
            dropped.append(f"{entry} (the active virtualenv's)")
        elif not os.path.isabs(entry) or not exists(entry):
            dropped.append(f"{entry} (no such folder)")
        else:
            kept.append(entry)
    out = {"PATH": os.pathsep.join(kept or ["/usr/local/bin", "/usr/bin", "/bin"])}
    out |= {key: env[key] for key in LOCATION if env.get(key)}
    return Carried(out, dropped)


def _systemd(value: str, dollar: bool) -> str:
    """One value as systemd reads it inside double quotes: specifiers (%) and, in a command, variables ($)
    escaped. A newline cannot be written: refused."""
    if "\n" in value or "\r" in value:
        raise ValueError("a path or variable with a line break cannot go into a unit file")
    value = value.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%")
    return value.replace("$", "$$") if dollar else value


def command(python: str) -> list[str]:
    return [python, "-m", "muxtower", "serve"]


def unit(python: str, env: Mapping[str, str]) -> str:
    exec_start = " ".join(f'"{_systemd(arg, True)}"' for arg in command(python))
    environment = "\n".join(f'Environment="{_systemd(f"{k}={v}", False)}"' for k, v in env.items())
    return f"""{MARK}
[Unit]
Description=muxtower
StartLimitIntervalSec=120
StartLimitBurst=5

[Service]
Type=simple
ExecStart={exec_start}
{environment}
Restart=on-failure
RestartSec=5
# Stopping or restarting muxtower ends muxtower only, not the tmux server your agents run in.
KillMode=process

[Install]
WantedBy=default.target
"""


def plist(python: str, env: Mapping[str, str], log: str) -> bytes:
    return plistlib.dumps({
        "Label": LABEL,
        "ProgramArguments": command(python),
        "EnvironmentVariables": dict(env),
        "RunAtLoad": True,
        "KeepAlive": {"SuccessfulExit": False},  # started again after a crash, not after a clean stop
        "ThrottleInterval": 10,
        "AbandonProcessGroup": True,  # a stop ends muxtower only, not the tmux server its agents run in
        "StandardOutPath": log,
        "StandardErrorPath": log,
        PLIST_MARK: PLIST_MARK_VALUE,
    })  # fmt: skip


def is_ours_unit(text: str) -> bool:
    return text.startswith(MARK)


def is_ours_plist(data: bytes) -> bool:
    try:
        return bool(plistlib.loads(data).get(PLIST_MARK) == PLIST_MARK_VALUE)
    except (plistlib.InvalidFileException, ValueError, AttributeError):
        return False
