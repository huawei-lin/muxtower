"""The commands of one update, per install kind: what fetches (every network step, before anything changes), what
installs (offline, from what was fetched, in place), and what checks the result (the design:
`plans/hub-update/DESIGN.md` §2.1). Proved in scratch homes on pipx 1.4.3, 1.17.10 and 1.21.4 (each backend, with
pipx's shared libraries fresh, older than 30 days, or gone) and uv 0.13:

- pipx: `pipx upgrade` in the existing venv, pinned through its environment (`PIP_CONSTRAINT`, and `UV_CONSTRAINT`
  with `UV_OFFLINE` for a venv pipx made with its uv backend). Never `--pip-args` (pipx keeps those in its record:
  `upgrade-all` then fails, `reinstall` removes the venv), never `install --force` (it records the pin). Its record
  keeps `muxtower` unpinned and says the new version. The fetch and the checks go through `pipx runpip`: pipx's own
  pip or uv for that venv (a uv-backed venv has no pip), and pipx refreshes its shared libraries there, online,
  before anything changes (a pipx from 1.17 wants `pip >= 26.1` in them).
- uv tool, uv pip: `uv pip install --python <the env's interpreter>`: uv's receipt is left unpinned, `uv tool list`
  says the new version. Never `uv tool install muxtower==X` (it pins the receipt) nor `UV_CONSTRAINT` with
  `uv tool upgrade` (ignored: it installs the latest).
- pip: its own interpreter's pip.

Never `-v`: verbose output lists index URLs."""

import json
import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from muxtower.updates.install import PACKAGE, Install
from muxtower.updates.models import InstallKind

PIP_FLAGS = ["--disable-pip-version-check", "--no-input"]
VERIFY = "import muxtower.app, muxtower; print(muxtower.__version__)"


@dataclass(frozen=True)
class Plan:
    fetch: list[str]
    install: list[str]
    install_env: dict[str, str] = field(default_factory=dict)  # over the daemon's own environment
    check: list[str] = field(default_factory=list)
    fetch_env: dict[str, str] = field(default_factory=dict)
    check_env: dict[str, str] = field(default_factory=dict)
    verify: list[str] = field(default_factory=list)
    cli: list[str] = field(default_factory=list)  # the command's own entry path: `muxtower --version`
    wheels: Path | None = None  # where the fetch leaves the wheels it downloaded (pip, pipx), to check one's sha256
    pipx_record: Path | None = None  # pipx's record of the venv, which must say the new version


def pipx_backend(prefix: Path) -> str:
    """The backend pipx records for its venv (pipx 1.17 and later: `pip` or `uv`); `pip` before it said."""
    try:
        recorded = json.loads((prefix / "pipx_metadata.json").read_text()).get("backend")
    except (OSError, ValueError, AttributeError):
        return "pip"
    return "uv" if recorded == "uv" else "pip"


def _joined(mine: str, ours: Path) -> str:
    return f"{mine.strip()} {ours}".strip()  # the owner's own constraints stay, ours appended


def plan(
    install: Install,
    tool: str | None,
    version: str,
    work: Path,
    environ: Mapping[str, str] = os.environ,
    uv: str | None = None,
) -> Plan:
    """`tool`: pipx or uv by path, for those kinds. `work`: this run's own folder. `uv`: for a venv pipx made with
    uv, the uv to put on PATH for pipx (eligibility found it; None when pipx brings its own)."""
    py = install.python
    requirement = f"{PACKAGE}=={version}"
    verify = [py, "-I", "-c", VERIFY]  # -I: never a checkout in the working folder, nor PYTHON* variables
    cli = [py, "-I", "-m", PACKAGE, "--version"]
    if install.kind in (InstallKind.UV_TOOL, InstallKind.UV_PIP):
        assert tool is not None  # noqa: S101 - eligibility found it
        return Plan(
            fetch=[  # --refresh-package: uv's cached index page may predate the release
                tool,
                "pip",
                "install",
                "--python",
                py,
                "--refresh-package",
                PACKAGE,
                "--target",
                str(work / "stage"),
                requirement,
            ],
            install=[tool, "pip", "install", "--python", py, requirement],
            install_env={"UV_OFFLINE": "1"},
            check=[tool, "pip", "check", "--python", py],
            verify=verify,
            cli=cli,
        )
    wheels = work / "wheels"
    fetch = [py, "-m", "pip", "download", *PIP_FLAGS, "--no-cache-dir", "-d", str(wheels), requirement]
    offline = {"PIP_NO_INDEX": "1", "PIP_FIND_LINKS": str(wheels)}
    check = [py, "-m", "pip", "check", "--disable-pip-version-check"]
    if install.kind == InstallKind.PIPX:
        assert tool is not None  # noqa: S101 - eligibility found it
        prefix = Path(install.prefix)
        pin = work / "pin.txt"
        runpip = [tool, "runpip", prefix.name]
        env = {**offline, "PIP_CONSTRAINT": _joined(environ.get("PIP_CONSTRAINT", ""), pin)}
        if prefix.parent.name == "venvs":  # the pipx home this venv is in, whatever the daemon's own environment says
            env["PIPX_HOME"] = str(prefix.parent.parent)
        uv_backed = pipx_backend(prefix) == "uv"
        if uv_backed:
            env |= {"UV_OFFLINE": "1", "UV_CONSTRAINT": _joined(environ.get("UV_CONSTRAINT", ""), pin)}
        home = {"PIPX_HOME": env["PIPX_HOME"]} if "PIPX_HOME" in env else {}
        folders = [p for p in environ.get("PATH", "").split(os.pathsep) if p]
        if uv_backed and uv is not None and str(Path(uv).parent) not in folders:
            # pipx looks for uv only on PATH, and a service's PATH may lack its folder: added last, so it shadows
            # nothing pipx's own subprocesses would find first
            env["PATH"] = home["PATH"] = os.pathsep.join([*folders, str(Path(uv).parent)])
        return Plan(
            fetch=[*runpip, "install", "--refresh-package", PACKAGE, "--target", str(work / "stage"), requirement]
            if uv_backed
            else [*runpip, "download", "--no-input", "--no-cache-dir", "-d", str(wheels), requirement],
            fetch_env=home,
            install=[tool, "upgrade", prefix.name],
            install_env=env,
            check=[*runpip, "check"],
            check_env=home,
            verify=verify,
            cli=cli,
            wheels=None if uv_backed else wheels,  # uv checks each file against the index's own hashes
            pipx_record=prefix / "pipx_metadata.json",
        )
    return Plan(
        fetch=fetch,
        install=[py, "-m", "pip", "install", *PIP_FLAGS, "--no-cache-dir", requirement],
        install_env=offline,
        check=check,
        verify=verify,
        cli=cli,
        wheels=wheels,
    )


def pin_file(work: Path, version: str) -> Path:
    pin = work / "pin.txt"
    pin.write_text(f"{PACKAGE}=={version}\n")
    return pin
