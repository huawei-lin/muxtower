"""How this muxtower was installed, read from its own environment, so the app can give the one command that
updates it.

- brew: the environment is a keg's `libexec`, `<prefix>/Cellar/muxtower/<version>/libexec`, the keg holding brew's
  `INSTALL_RECEIPT.json`. Checked first: brew's pip writes `INSTALLER` = `pip`. Brew owns the Cellar, and
  `brew upgrade` removes the running keg at once, so it is updated by hand and restarted, and whatever outlives this
  process names the keg through `<prefix>/opt/muxtower`, which always points at the current one (`stable_python`).
- uv tool: the environment has uv's `uv-receipt.toml` (uv keeps each tool in `<uv tools>/<name>`).
- pipx: the environment has `pipx_metadata.json`, or sits in pipx's `<home>/venvs/<app>` (as `nodes/update.py`).
- pip / uv pip: the distribution's `INSTALLER` file says `pip` or `uv`; the command names this interpreter.
- anything else (a system package, conda, a wheel copied by hand): the usual commands, one per way."""

import functools
import importlib.metadata
import os
import shlex
import sys
from dataclasses import dataclass, field
from pathlib import Path

from muxtower.updates.models import InstallKind

PACKAGE = "muxtower"
BREW_COMMAND = f"brew update && brew upgrade {PACKAGE}"  # brew looks at its taps only once a day by itself


@dataclass(frozen=True)
class Install:
    kind: InstallKind
    commands: list[str]
    prefix: str = field(default="", compare=False)  # the environment muxtower runs from (`sys.prefix`)
    python: str = field(default="", compare=False)  # its interpreter (`sys.executable`)
    # the same interpreter by a path that outlives an upgrade, for what this process writes for later (hook commands)
    stable_python: str = field(default="", compare=False)


def brew_prefix(prefix: str) -> Path | None:
    """Brew's prefix (`/opt/homebrew`, `/usr/local`, `/home/linuxbrew/.linuxbrew`, …) when `prefix` is muxtower's
    keg's environment, else None. Read from the path itself: a service's environment has no HOMEBREW_PREFIX."""
    env = Path(os.path.realpath(prefix))
    keg = env.parent
    if env.name != "libexec" or keg.parent.name != PACKAGE or keg.parent.parent.name != "Cellar":
        return None
    return keg.parent.parent.parent if (keg / "INSTALL_RECEIPT.json").is_file() else None


def _installer() -> str:
    try:
        return (importlib.metadata.distribution(PACKAGE).read_text("INSTALLER") or "").strip().lower()
    except importlib.metadata.PackageNotFoundError:
        return ""


def detect(prefix: str = sys.prefix, executable: str = sys.executable, installer: str | None = None) -> Install:
    env = Path(prefix)
    where = {"prefix": prefix, "python": executable, "stable_python": executable}
    brew = brew_prefix(prefix)
    if brew is not None:
        where["stable_python"] = str(brew / "opt" / PACKAGE / "libexec" / "bin" / "python")
        return Install(InstallKind.BREW, [BREW_COMMAND], **where)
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


def stable_python() -> str:
    """This daemon's interpreter by a path that outlives an upgrade (`opt` for a brew install, else itself)."""
    return _detected().stable_python


@functools.cache
def _detected() -> Install:
    return detect()
