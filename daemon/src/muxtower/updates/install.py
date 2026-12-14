"""How this muxtower was installed, read from its own environment, so the app can give the one command that
updates it.

- uv tool: the environment has uv's `uv-receipt.toml` (uv keeps each tool in `<uv tools>/<name>`).
- pipx: the environment has `pipx_metadata.json`, or sits in pipx's `<home>/venvs/<app>` (as `nodes/update.py`).
- pip / uv pip: the distribution's `INSTALLER` file says `pip` or `uv`; the command names this interpreter.
- anything else (a system package, conda, a wheel copied by hand): the usual commands, one per way."""

import importlib.metadata
import os
import shlex
import sys
from dataclasses import dataclass, field
from pathlib import Path

from muxtower.updates.models import InstallKind

PACKAGE = "muxtower"


@dataclass(frozen=True)
class Install:
    kind: InstallKind
    commands: list[str]
    prefix: str = field(default="", compare=False)  # the environment muxtower runs from (`sys.prefix`)
    python: str = field(default="", compare=False)  # its interpreter (`sys.executable`)


def _installer() -> str:
    try:
        return (importlib.metadata.distribution(PACKAGE).read_text("INSTALLER") or "").strip().lower()
    except importlib.metadata.PackageNotFoundError:
        return ""


def detect(prefix: str = sys.prefix, executable: str = sys.executable, installer: str | None = None) -> Install:
    env = Path(prefix)
    where = {"prefix": prefix, "python": executable}
    if (env / "uv-receipt.toml").is_file():
        return Install(InstallKind.UV_TOOL, [f"uv tool upgrade {PACKAGE}"], **where)
    if (env / "pipx_metadata.json").is_file() or os.path.basename(os.path.dirname(prefix)) == "venvs":
        return Install(InstallKind.PIPX, [f"pipx upgrade {PACKAGE}"], **where)
    tool = _installer() if installer is None else installer
    python = shlex.quote(executable)
    if tool == "pip":
        return Install(InstallKind.PIP, [f"{python} -m pip install --upgrade {PACKAGE}"], **where)
    if tool == "uv":
        return Install(InstallKind.UV_PIP, [f"uv pip install --python {python} --upgrade {PACKAGE}"], **where)
    return Install(
        InstallKind.UNKNOWN,
        [f"pipx upgrade {PACKAGE}", f"uv tool upgrade {PACKAGE}", f"pip install --upgrade {PACKAGE}"],
        **where,
    )
