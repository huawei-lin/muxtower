"""One update of the hub's own environment, in phases, so that a failure leaves it as it was:

1. fetch: every network step (the wheels, or uv's cache), before anything changes; the muxtower wheel's sha256
   checked against PyPI's;
2. snapshot: a real copy of the whole environment (site-packages, its scripts, pipx's or uv's record), once there
   is room for it (twice the environment's size free, before the fetch and again after it);
3. install, offline, in place;
4. verify: a fresh interpreter imports the new version, the dependency check finds nothing new, pipx's record says it;
5. on any failure in 3 or 4, the snapshot put back in place (no network needed, the old dependencies exactly).

Between 3 and the restart the old process runs over new files: a module it imports lazily then is the new one's.
The window is kept short (an offline install, a 30 s check, then the restart). Every output kept is redacted."""

import hashlib
import json
import logging
import os
import re
import shlex
import shutil
import signal
import subprocess
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from muxtower.errors import Unavailable
from muxtower.updates.install import PACKAGE, Install
from muxtower.updates.models import RunState
from muxtower.updates.redact import redact, tail
from muxtower.updates.steps import Plan, pin_file

logger = logging.getLogger("muxtower.updates")

FETCH_SECONDS = 300
INSTALL_SECONDS = 120
VERIFY_SECONDS = 30
# Never passed on: a checkout on PYTHONPATH (its muxtower, not the installed one), verbose output (it lists index
# URLs), pipx's cooldown (the owner asked for this version: it must not be left out as too new)
DROPPED = frozenset({"PYTHONPATH", "PIP_VERBOSE", "UV_VERBOSE", "PIPX_COOLDOWN"})
BROKEN = "putting the old version back failed too: the environment may be broken, run the command on the machine"

_MUXTOWER = re.compile(r"\bmuxtower[ =]+\S+", re.IGNORECASE)

RunCommand = Callable[[list[str], Mapping[str, str], float, Path], tuple[int, str]]


class StepFailed(Exception):
    """Its message is already redacted: it goes to the log, the API and the stored run as it is."""


@dataclass(frozen=True)
class Outcome:
    error: str | None = None  # None: installed and verified; the restart is next
    rolled_back: bool = False


def run_command(argv: list[str], extra: Mapping[str, str], timeout: float, cwd: Path) -> tuple[int, str]:
    """Runs one step, output captured (never streamed, never verbose), killed with what it started past `timeout`."""
    env = {k: v for k, v in os.environ.items() if k not in DROPPED}
    env["PIP_DISABLE_PIP_VERSION_CHECK"] = "1"
    env.update(extra)
    process = subprocess.Popen(  # noqa: S603 - argv from the plan, no shell
        argv, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, start_new_session=True,
    )  # fmt: skip
    try:
        out, _ = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        os.killpg(process.pid, signal.SIGKILL)
        process.communicate()
        raise
    return process.returncode, out or ""


def env_size(root: Path) -> int:
    total = 0
    for folder, _, files in os.walk(root):
        for name in files:
            try:
                total += os.lstat(os.path.join(folder, name)).st_size
            except OSError:
                continue
    return total


def same_device(work: Path, prefix: Path) -> bool:
    return os.stat(work).st_dev == os.stat(prefix.parent).st_dev


def recovery(prefix: Path, work: Path) -> str:
    """The command that puts the old version back by hand, should the new one not start."""
    env, snapshot = shlex.quote(str(prefix)), shlex.quote(str(work / "snapshot"))
    bad = shlex.quote(f"{prefix}.bad")
    try:
        move = "mv" if same_device(work, prefix) else "cp -a"
    except OSError:
        move = "cp -a"  # works across file systems too
    return f"mv {env} {bad} && {move} {snapshot} {env}"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


class Runner:
    def __init__(
        self,
        run: RunCommand = run_command,
        digests: Callable[[str], dict[str, str]] | None = None,  # version -> {wheel file name: sha256}
        free: Callable[[Path], int] = lambda p: shutil.disk_usage(p).free,
        size: Callable[[Path], int] = env_size,
    ) -> None:
        self.run = run
        self.digests = digests or (lambda _version: {})
        self.free = free
        self.size = size

    def perform(
        self, install: Install, plan: Plan, version: str, work: Path, phase: Callable[[RunState], None]
    ) -> Outcome:
        prefix = Path(install.prefix)
        try:
            phase(RunState.FETCHING)
            need = 2 * self.size(prefix)  # the copy, and the install beside it
            self._room(work, need, "")
            pin_file(work, version)
            before = self._problems(plan, work)
            self._step(plan.fetch, plan.fetch_env, FETCH_SECONDS, work, "downloading")
            if plan.wheels is not None:
                self._check_digest(plan.wheels, version)
            self._room(work, need, " after the download")  # what it took (wheels, uv's cache, its stage) is gone
            phase(RunState.INSTALLING)
            shutil.copytree(prefix, work / "snapshot", symlinks=True)
        except StepFailed as exc:
            return Outcome(str(exc))
        except OSError as exc:
            return Outcome(redact(f"before installing: {exc}"))
        try:
            self._step(plan.install, plan.install_env, INSTALL_SECONDS, work, "installing")
            phase(RunState.VERIFYING)
            self._verify(plan, install, version, work, before)
        except (StepFailed, OSError) as exc:
            error = str(exc) if isinstance(exc, StepFailed) else redact(f"installing: {exc}")
            restored = self._restore(prefix, work)
            return Outcome(error if restored else f"{error}; {BROKEN}", rolled_back=restored)
        return Outcome()

    # --- the steps -------------------------------------------------------------------------------

    def _step(self, argv: list[str], extra: Mapping[str, str], timeout: float, work: Path, what: str) -> str:
        try:
            code, out = self.run(argv, extra, timeout, work)
        except subprocess.TimeoutExpired:
            raise StepFailed(f"{what} took longer than {int(timeout)} s") from None
        except OSError as exc:
            raise StepFailed(redact(f"{what}: {exc}")) from None
        if code != 0:
            said = tail(out)
            logger.warning("update: %s failed (exit %d): %s", what, code, said)
            raise StepFailed(f"{what} failed: {said}" if said else f"{what} failed (exit {code})")
        return out

    def _room(self, work: Path, need: int, when: str) -> None:
        free = self.free(work)
        if free < need:
            raise StepFailed(f"not enough disk space{when}: {free >> 20} MB free, {need >> 20} MB needed")

    def _check_digest(self, wheels: Path, version: str) -> None:
        files = sorted(wheels.glob(f"{PACKAGE}-{version}-*.whl"))
        if not files:
            raise StepFailed(f"the download has no {PACKAGE} {version} wheel")
        try:
            expected = self.digests(version)
        except Unavailable as exc:
            raise StepFailed(redact(f"could not check the download against PyPI: {exc}")) from None
        for wheel in files:
            if expected.get(wheel.name) != _sha256(wheel):
                logger.error("update: %s does not match the sha256 PyPI gives for it", wheel.name)
                raise StepFailed(f"the downloaded {wheel.name} does not match PyPI's sha256")

    def _problems(self, plan: Plan, work: Path) -> set[str]:
        """What the dependency check says, muxtower's own version left out (a problem it had stays the same one)."""
        try:
            code, out = self.run(plan.check, plan.check_env, VERIFY_SECONDS, work)
        except (OSError, subprocess.TimeoutExpired):
            return {"the dependency check did not run"}
        if code == 0:
            return set()
        return {_MUXTOWER.sub("muxtower *", redact(line.strip())) for line in out.splitlines() if line.strip()}

    def _verify(self, plan: Plan, install: Install, version: str, work: Path, before: set[str]) -> None:
        out = self._step(plan.verify, {}, VERIFY_SECONDS, work, "checking the new version")
        said = (out.strip().splitlines() or [""])[-1].strip()
        if said != version:
            raise StepFailed(f"the environment runs {said or 'nothing'} after installing {version}")
        cli = self._step(plan.cli, {}, VERIFY_SECONDS, work, "running the new muxtower command")
        if f"muxtower {version}" not in cli:
            raise StepFailed(f"the new muxtower command says {tail(cli, 120) or 'nothing'}, not {version}")
        new = self._problems(plan, work) - before
        if new:
            raise StepFailed("the dependency check found: " + "; ".join(sorted(new))[:400])
        if plan.pipx_record is not None:
            try:
                recorded = json.loads(plan.pipx_record.read_text())["main_package"]["package_version"]
            except (OSError, ValueError, KeyError, TypeError):
                recorded = None
            if recorded != version:
                raise StepFailed(f"pipx's record says {recorded or 'nothing'}, not {version}")

    def _restore(self, prefix: Path, work: Path) -> bool:
        """The snapshot back in place of what the install left, never half of it: renamed when on one file system;
        else copied next to the environment first (`<env>.update-restore`), then swapped in by two renames."""
        snapshot, failed = work / "snapshot", work / "failed"
        try:
            if same_device(work, prefix):
                os.rename(prefix, failed)
                try:
                    os.rename(snapshot, prefix)
                except OSError:
                    os.rename(failed, prefix)  # never leave no environment at all
                    raise
            else:
                staged = prefix.with_name(prefix.name + ".update-restore")
                aside = prefix.with_name(prefix.name + ".update-failed")
                try:
                    shutil.copytree(snapshot, staged, symlinks=True)
                except OSError:
                    shutil.rmtree(staged, ignore_errors=True)  # a partial copy goes; the environment is untouched
                    raise
                os.rename(prefix, aside)
                try:
                    os.rename(staged, prefix)
                except OSError:
                    os.rename(aside, prefix)
                    raise
                shutil.rmtree(aside, ignore_errors=True)
        except OSError as exc:
            logger.error("update: putting the old version back failed: %s", redact(str(exc)))
            return False
        logger.warning("update: the old version was put back")
        return True
