"""Whether the hub can install a release on itself, and with which tool: read once from the install, never from
the request. When it cannot, the app shows the copyable commands with the reason.

It can only in an environment of its own (a venv, pipx's, uv's) that it may write, outside a container (an
install there is lost when the container is made again: rebuild the image), with the tool that made it found
(pipx at least 1.4; proved on 1.4.3, 1.17.10 and 1.21.4, each with the backends it has: its `upgrade` keeps the
record unpinned and the venv in place, `steps.py`).
Never a system Python (sudo, PEP 668), never a `--user` install, never a Homebrew keg (brew owns the Cellar)."""

import os
import re
import shutil
import subprocess
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from muxtower.updates.install import Install
from muxtower.updates.models import InstallKind
from muxtower.updates.steps import pipx_backend

PIPX_OLDEST = (1, 4)
# Off a service's PATH: where pipx and uv are usually installed.
PLACES = ("~/.local/bin", "~/.cargo/bin", "/opt/homebrew/bin", "/usr/local/bin")
CONTAINER_MARKS = ("/.dockerenv", "/run/.containerenv")


@dataclass(frozen=True)
class Eligibility:
    tool: str | None  # pipx or uv, by path; None for pip, or when it cannot
    cannot: str | None  # None: it can
    uv: str | None = None  # a venv pipx made with uv: the uv pipx is to find on PATH (None: its own, bundled)


def find_tool(name: str, path: str | None = None) -> str | None:
    found = shutil.which(name, path=path)
    if found:
        return found
    for place in PLACES:
        candidate = os.path.join(os.path.expanduser(place), name)
        if os.access(candidate, os.X_OK):
            return candidate
    return None


def _version(text: str) -> tuple[int, ...] | None:
    found = re.search(r"(\d+)\.(\d+)(?:\.(\d+))?", text)
    return tuple(int(n) for n in found.groups() if n is not None) if found else None


def pipx_version(pipx: str) -> tuple[int, ...] | None:
    try:
        done = subprocess.run([pipx, "--version"], capture_output=True, text=True, timeout=20, check=False)  # noqa: S603
    except (OSError, subprocess.SubprocessError):
        return None
    return _version(done.stdout) if done.returncode == 0 else None


def bundled_uv(pipx: str) -> str | None:
    """The uv pipx carries itself (`pipx[uv]`), which it prefers to one on PATH: asked of pipx's own interpreter."""
    try:
        with open(pipx, "rb") as script:
            first = script.readline(512)
    except OSError:
        return None
    if not first.startswith(b"#!"):
        return None
    python = first[2:].decode(errors="replace").strip().split()
    if not python:
        return None
    try:
        done = subprocess.run(  # noqa: S603 - pipx's own interpreter, from its script
            [*python, "-I", "-c", "import uv; print(uv.find_uv_bin())"],
            capture_output=True, text=True, timeout=20, check=False,
        )  # fmt: skip
    except (OSError, subprocess.SubprocessError):
        return None
    found = done.stdout.strip()
    return found if done.returncode == 0 and found and os.access(found, os.X_OK) else None


def eligibility(
    install: Install,
    *,
    base_prefix: str,
    environ: Mapping[str, str] = os.environ,
    exists: Callable[[str], bool] = os.path.exists,
    writable: Callable[[str], bool] = lambda p: os.access(p, os.W_OK),
    find: Callable[[str], str | None] = find_tool,
    pipx_at: Callable[[str], tuple[int, ...] | None] = pipx_version,
    pipx_uv: Callable[[str], str | None] = bundled_uv,
    system: str = os.name,
) -> Eligibility:
    if system == "nt":  # an exec there is a new process: a service manager would take the old one for ended
        return Eligibility(None, "updating from the app is not supported on Windows: run the command")
    if install.kind == InstallKind.BREW:
        return Eligibility(
            None, f"Homebrew manages muxtower here: run `{install.commands[0]}`, then restart muxtower (brew removes"
            " the running version at once)"
        )  # fmt: skip
    if install.kind == InstallKind.UNKNOWN:
        return Eligibility(None, "how muxtower was installed here is not known: run the command that matches it")
    if "container" in environ or any(exists(mark) for mark in CONTAINER_MARKS):
        return Eligibility(None, "muxtower runs in a container here: rebuild the image")
    if install.prefix == base_prefix:  # a system Python, or a --user install into one
        return Eligibility(None, "muxtower is installed in the system's Python, not an environment of its own")
    if not writable(install.prefix):
        return Eligibility(None, "muxtower's environment cannot be written by this daemon")
    command = install.commands[0]
    if install.kind == InstallKind.PIPX:
        pipx = find("pipx")
        if pipx is None:
            return Eligibility(None, f"pipx is not found by the daemon: run `{command}`")
        version = pipx_at(pipx)
        if version is None or version < PIPX_OLDEST:
            return Eligibility(None, f"pipx too old (1.4 or later updates from the app): run `{command}`")
        if pipx_backend(Path(install.prefix)) != "uv" or pipx_uv(pipx):
            return Eligibility(pipx, None)
        uv = find("uv")  # pipx itself looks only on PATH: the run adds this one's folder there
        if uv is None:
            return Eligibility(None, f"pipx made muxtower's environment with uv, and uv is not found: run `{command}`")
        return Eligibility(pipx, None, uv=uv)
    if install.kind in (InstallKind.UV_TOOL, InstallKind.UV_PIP):
        uv = find("uv")
        if uv is None:
            return Eligibility(None, f"uv is not found by the daemon: run `{command}`")
        return Eligibility(uv, None)
    return Eligibility(None, None)  # pip: its own interpreter
