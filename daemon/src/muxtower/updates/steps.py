"""The commands of one update, per install kind: what fetches (every network step, before anything changes), what
installs (offline, from what was fetched, in place), and what checks the result. Proved in scratch homes on
pipx 1.4.3 and uv 0.13 (the design: `plans/hub-update/DESIGN.md` §2.1):

- pipx: `pipx upgrade` in the existing venv, pinned by `PIP_CONSTRAINT` in its environment. Never `--pip-args`
  (pipx keeps those in its record: `upgrade-all` then fails, `reinstall` removes the venv), never
  `install --force` (it records the pin). Its record keeps `muxtower` unpinned and says the new version.
- uv tool, uv pip: `uv pip install --python <the env's interpreter>`: uv's receipt is left unpinned, `uv tool list`
  says the new version. Never `uv tool install muxtower==X` (it pins the receipt) nor `UV_CONSTRAINT` with
  `uv tool upgrade` (ignored: it installs the latest).
- pip: its own interpreter's pip.

Never `-v`: verbose output lists index URLs."""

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
    verify: list[str] = field(default_factory=list)
    cli: list[str] = field(default_factory=list)  # the command's own entry path: `muxtower --version`
    wheels: Path | None = None  # where the fetch leaves the wheels it downloaded (pip, pipx), to check one's sha256
    pipx_record: Path | None = None  # pipx's record of the venv, which must say the new version


def plan(install: Install, tool: str | None, version: str, work: Path, environ: Mapping[str, str] = os.environ) -> Plan:
    """`tool`: pipx or uv by path, for those kinds. `work`: this run's own folder."""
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
        pin = work / "pin.txt"
        mine = environ.get("PIP_CONSTRAINT", "").strip()  # the owner's own constraints stay, ours appended
        venvs = Path(install.prefix).parent
        env = {**offline, "PIP_CONSTRAINT": f"{mine} {pin}".strip()}
        if venvs.name == "venvs":  # the pipx home this venv is in, whatever the daemon's own environment says
            env["PIPX_HOME"] = str(venvs.parent)
        return Plan(
            fetch=fetch,
            install=[tool, "upgrade", Path(install.prefix).name],
            install_env=env,
            check=check,
            verify=verify,
            cli=cli,
            wheels=wheels,
            pipx_record=Path(install.prefix) / "pipx_metadata.json",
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
