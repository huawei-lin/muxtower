"""The hub updating itself from the app (`updates/installer.py`, `runner.py`, `steps.py`, `eligible.py`,
`redact.py`, `infra/restart.py`). No test installs anything or reaches the network: every command is a fake,
the environments are folders in tmp_path, and any socket a test opens fails it."""

import hashlib
import json
import os
import signal
import socket
import subprocess
import sys
import time
from collections.abc import Callable, Iterator, Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import muxtower
from muxtower.auth.ports import CLI_TOKEN_NAME
from muxtower.errors import Conflict, Unavailable
from muxtower.infra.audit import AuditLog
from muxtower.infra.db import Database
from muxtower.infra.restart import Restarter, self_command, sweep_children
from muxtower.updates.eligible import Eligibility, eligibility
from muxtower.updates.install import Install
from muxtower.updates.installer import HubInstaller
from muxtower.updates.models import InstallKind, RunState, UpdateRun
from muxtower.updates.redact import redact, tail
from muxtower.updates.releases import wheel_digests
from muxtower.updates.repository import SqliteKnownStore, SqliteRunStore
from muxtower.updates.runner import BROKEN, Outcome, Runner, run_command
from muxtower.updates.service import UpdateCheck
from muxtower.updates.steps import plan
from tests.test_update_check import NOW, Clock, FakeReleases, pypi

OLD, NEW = "0.1.200", "0.1.201"
SECRET_URL = "https://user:secret@index.example/simple/tok123/?k=v"


@pytest.fixture(autouse=True)
def no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*_: Any, **__: Any) -> None:
        raise AssertionError("a test reached for the network")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)


# --- redaction ----------------------------------------------------------------------------------


def test_every_url_is_cut_to_its_scheme_and_host() -> None:
    said = f"Looking in indexes: {SECRET_URL}\nERROR: 'http://me:pw@mirror.example:8080/a/b' (from git+ssh://git@host.example/x)"
    assert redact(said) == (
        "Looking in indexes: https://index.example\nERROR: 'http://mirror.example:8080' (from git+ssh://host.example)"
    )
    assert "secret" not in tail("x" * 2000 + SECRET_URL) and "tok123" not in tail("x" * 2000 + SECRET_URL)
    assert len(tail("y" * 5000)) == 800


# --- who can install, and with what -------------------------------------------------------------


def _install(kind: InstallKind, prefix: str = "/home/u/.local/share/pipx/venvs/muxtower") -> Install:
    return Install(kind, ["the command"], prefix=prefix, python=f"{prefix}/bin/python")


def _eligible(kind: InstallKind, **over: Any) -> Eligibility:
    args: dict[str, Any] = dict(
        base_prefix="/usr", environ={}, exists=lambda _p: False, writable=lambda _p: True,
        find=lambda name: f"/bin/{name}", pipx_at=lambda _p: (1, 4, 3), system="posix",
    )  # fmt: skip
    args.update(over)
    return eligibility(_install(kind), **args)


def test_it_installs_itself_only_where_it_safely_can() -> None:
    assert _eligible(InstallKind.PIPX) == Eligibility("/bin/pipx", None)
    assert _eligible(InstallKind.UV_TOOL) == Eligibility("/bin/uv", None)
    assert _eligible(InstallKind.PIP) == Eligibility(None, None)
    refused = {
        "unknown": _eligible(InstallKind.UNKNOWN),
        "container": _eligible(InstallKind.PIP, exists=lambda p: p == "/.dockerenv"),
        "podman": _eligible(InstallKind.PIP, environ={"container": "podman"}),
        "system python": _eligible(InstallKind.PIP, base_prefix="/home/u/.local/share/pipx/venvs/muxtower"),
        "read only": _eligible(InstallKind.PIP, writable=lambda _p: False),
        "no pipx": _eligible(InstallKind.PIPX, find=lambda _n: None),
        "old pipx": _eligible(InstallKind.PIPX, pipx_at=lambda _p: (1, 2, 0)),
        "no uv": _eligible(InstallKind.UV_PIP, find=lambda _n: None),
        "windows": _eligible(InstallKind.PIP, system="nt"),
    }
    for case, found in refused.items():
        assert found.cannot and found.tool is None, case
    assert "rebuild the image" in (refused["container"].cannot or "")
    assert "pipx too old" in (refused["old pipx"].cannot or "") and "the command" in (refused["old pipx"].cannot or "")


def test_the_commands_are_pinned_in_place_and_leave_the_tools_records_unpinned(tmp_path: Path) -> None:
    work = tmp_path / "run"
    pipx = plan(_install(InstallKind.PIPX), "/bin/pipx", NEW, work, environ={})
    py = "/home/u/.local/share/pipx/venvs/muxtower/bin/python"
    home = {"PIPX_HOME": "/home/u/.local/share/pipx"}
    # through pipx's own pip for the venv: it refreshes its shared libraries online, before anything changes
    assert pipx.fetch == ["/bin/pipx", "runpip", "muxtower", "download", "--no-input", "--no-cache-dir",
                          "-d", str(work / "wheels"), f"muxtower=={NEW}"]  # fmt: skip
    assert pipx.fetch_env == home and pipx.check_env == home
    assert pipx.check == ["/bin/pipx", "runpip", "muxtower", "check"] and pipx.wheels == work / "wheels"
    assert pipx.install == ["/bin/pipx", "upgrade", "muxtower"]  # never --pip-args: pipx would keep them
    assert pipx.install_env == {
        "PIP_NO_INDEX": "1", "PIP_FIND_LINKS": str(work / "wheels"), "PIP_CONSTRAINT": str(work / "pin.txt"),
        "PIPX_HOME": "/home/u/.local/share/pipx",
    }  # fmt: skip
    mine = plan(_install(InstallKind.PIPX), "/bin/pipx", NEW, work, environ={"PIP_CONSTRAINT": "/etc/c.txt"})
    assert mine.install_env["PIP_CONSTRAINT"] == f"/etc/c.txt {work / 'pin.txt'}"  # the owner's own stays
    assert pipx.verify == [py, "-I", "-c", "import muxtower.app, muxtower; print(muxtower.__version__)"]
    assert pipx.cli == [py, "-I", "-m", "muxtower", "--version"]
    uv = plan(_install(InstallKind.UV_TOOL, "/home/u/.local/share/uv/tools/muxtower"), "/bin/uv", NEW, work)
    uvpy = "/home/u/.local/share/uv/tools/muxtower/bin/python"
    assert uv.fetch == [
        "/bin/uv",
        "pip",
        "install",
        "--python",
        uvpy,
        "--refresh-package",
        "muxtower",
        "--target",
        str(work / "stage"),
        f"muxtower=={NEW}",
    ]
    assert uv.install == ["/bin/uv", "pip", "install", "--python", uvpy, f"muxtower=={NEW}"]
    assert uv.install_env == {"UV_OFFLINE": "1"} and uv.check == ["/bin/uv", "pip", "check", "--python", uvpy]
    pip = plan(_install(InstallKind.PIP, "/srv/env"), None, NEW, work)
    assert pip.fetch == ["/srv/env/bin/python", "-m", "pip", "download", "--disable-pip-version-check", "--no-input",
                         "--no-cache-dir", "-d", str(work / "wheels"), f"muxtower=={NEW}"]  # fmt: skip
    assert pip.install == ["/srv/env/bin/python", "-m", "pip", "install", "--disable-pip-version-check", "--no-input",
                           "--no-cache-dir", f"muxtower=={NEW}"]  # fmt: skip
    assert pip.install_env == {"PIP_NO_INDEX": "1", "PIP_FIND_LINKS": str(work / "wheels")}
    for each in (pipx, uv, pip):
        assert not any(a in ("-v", "--verbose") for a in each.fetch + each.install)


# --- the run's phases ---------------------------------------------------------------------------

WHEEL = f"muxtower-{NEW}-py3-none-any.whl"


class Machine:
    """A fake environment and installer: records each command, does what a real one would to the folder."""

    def __init__(self, tmp_path: Path, kind: InstallKind = InstallKind.PIPX) -> None:
        self.prefix = tmp_path / "venvs" / "muxtower"
        (self.prefix / "bin").mkdir(parents=True)
        (self.prefix / "lib").mkdir()
        (self.prefix / "lib" / "muxtower.py").write_text(OLD)
        (self.prefix / "pipx_metadata.json").write_text(json.dumps({"main_package": {"package_version": OLD}}))
        self.install = Install(
            kind, ["pipx upgrade muxtower"], prefix=str(self.prefix), python=str(self.prefix / "bin/python")
        )
        self.work = tmp_path / "work"
        self.work.mkdir()
        self.ran: list[str] = []
        self.fail: dict[str, tuple[int, str]] = {}
        self.wheel = b"the wheel"
        self.checked = [(0, "")]  # what the dependency check says, in turn (the last one stays)
        self.says = NEW  # what the new interpreter prints
        self.cli_says = NEW  # what `muxtower --version` prints

    def run(self, argv: list[str], extra: Mapping[str, str], timeout: float, cwd: Path) -> tuple[int, str]:
        step = (
            "cli"
            if "--version" in argv
            else "check"
            if "check" in argv
            else "verify"
            if "-c" in argv
            else "fetch"
            if ("download" in argv or "--target" in argv)
            else "install"
        )
        self.ran.append(step)
        if step in self.fail:
            if step == "install":  # a half-done install: the folder changed
                (self.prefix / "lib" / "muxtower.py").write_text("broken")
            return self.fail[step]
        if step == "fetch":
            wheels = Path(argv[argv.index("-d") + 1])
            wheels.mkdir()
            (wheels / WHEEL).write_bytes(self.wheel)
        if step == "install":
            assert extra.get("PIP_NO_INDEX") == "1"  # offline
            (self.prefix / "lib" / "muxtower.py").write_text(NEW)
            (self.prefix / "pipx_metadata.json").write_text(json.dumps({"main_package": {"package_version": NEW}}))
        if step == "verify":
            return 0, f"{self.says}\n"
        if step == "cli":
            return 0, f"muxtower {self.cli_says} (hub link protocol 1..8)\n"
        if step == "check":
            return self.checked.pop(0) if len(self.checked) > 1 else self.checked[0]
        return 0, ""

    def runner(self, digest: str | None = None, **over: Any) -> Runner:
        good = hashlib.sha256(self.wheel).hexdigest()
        return Runner(run=self.run, digests=lambda _v: {WHEEL: digest or good}, **over)

    def perform(self, runner: Runner) -> tuple[Outcome, list[RunState]]:
        phases: list[RunState] = []
        steps = plan(self.install, "/bin/pipx", NEW, self.work, environ={})
        return runner.perform(self.install, steps, NEW, self.work, phases.append), phases

    def version(self) -> str:
        return (self.prefix / "lib" / "muxtower.py").read_text()


def test_a_good_run_fetches_snapshots_installs_offline_and_verifies(tmp_path: Path) -> None:
    m = Machine(tmp_path)
    outcome, phases = m.perform(m.runner())
    assert outcome == Outcome()
    assert m.ran == ["check", "fetch", "install", "verify", "cli", "check"]
    assert phases == [RunState.FETCHING, RunState.INSTALLING, RunState.VERIFYING]
    assert m.version() == NEW and (m.work / "snapshot" / "lib" / "muxtower.py").read_text() == OLD
    assert (m.work / "pin.txt").read_text() == f"muxtower=={NEW}\n"


def test_a_fetch_that_fails_changes_nothing_and_says_why_without_secrets(tmp_path: Path) -> None:
    m = Machine(tmp_path)
    m.fail["fetch"] = (1, f"ERROR: Could not find a version that satisfies the requirement ({SECRET_URL})")
    outcome, _ = m.perform(m.runner())
    assert outcome.error and "index.example" in outcome.error and "secret" not in outcome.error
    assert "tok123" not in outcome.error and not outcome.rolled_back
    assert "install" not in m.ran and not (m.work / "snapshot").exists() and m.version() == OLD


def test_a_wheel_that_does_not_match_pypi_is_never_installed(tmp_path: Path) -> None:
    m = Machine(tmp_path)
    outcome, _ = m.perform(m.runner(digest="0" * 64))
    assert outcome.error and "sha256" in outcome.error and "install" not in m.ran
    m2 = Machine(tmp_path / "2")

    def offline(_v: str) -> dict[str, str]:
        raise Unavailable("pypi.org: ConnectError")

    outcome, _ = m2.perform(Runner(run=m2.run, digests=offline))
    assert outcome.error and "could not check" in outcome.error and "install" not in m2.ran


def test_too_little_disk_fails_before_anything(tmp_path: Path) -> None:
    m = Machine(tmp_path)
    outcome, _ = m.perform(m.runner(free=lambda _p: 100 << 20, size=lambda _p: 60 << 20))
    assert outcome.error == "not enough disk space: 100 MB free, 120 MB needed" and m.ran == []


def test_too_little_disk_after_the_download_fails_before_the_copy(tmp_path: Path) -> None:
    m = Machine(tmp_path)
    free = iter([200 << 20, 100 << 20])  # the download took 100 MB (a uv-backed venv fills uv's cache)
    outcome, _ = m.perform(m.runner(free=lambda _p: next(free), size=lambda _p: 60 << 20))
    assert outcome.error == "not enough disk space after the download: 100 MB free, 120 MB needed"
    assert "install" not in m.ran and not (m.work / "snapshot").exists() and m.version() == OLD


@pytest.mark.parametrize(
    "breaks",
    [
        lambda m: m.fail.__setitem__("install", (1, "ERROR: no space left")),
        lambda m: setattr(m, "says", OLD),
        lambda m: setattr(m, "cli_says", OLD),
        lambda m: setattr(m, "checked", [(0, ""), (1, "muxtower 0.1.201 has requirement x>=2, but you have x 1.")]),
    ],
    ids=["install fails", "wrong version after", "the command runs the old one", "a new dependency problem"],
)
def test_any_failure_after_the_snapshot_puts_the_old_environment_back(
    tmp_path: Path, breaks: Callable[[Machine], None]
) -> None:
    m = Machine(tmp_path)
    breaks(m)
    outcome, _ = m.perform(m.runner())
    assert outcome.error and outcome.rolled_back
    assert m.version() == OLD and json.loads((m.prefix / "pipx_metadata.json").read_text())["main_package"] == {
        "package_version": OLD
    }
    assert not (m.work / "snapshot").exists() and (m.work / "failed").is_dir()


def test_a_dependency_problem_that_was_there_before_is_not_a_failure(tmp_path: Path) -> None:
    m = Machine(tmp_path)
    m.checked = [(1, f"muxtower {OLD} has requirement y, which is not installed."),
                 (1, f"muxtower {NEW} has requirement y, which is not installed.")]  # fmt: skip
    outcome, _ = m.perform(m.runner())
    assert outcome == Outcome()


def test_a_restore_that_fails_says_the_environment_may_be_broken(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    m = Machine(tmp_path)
    m.fail["install"] = (1, "nope")
    runner = m.runner()
    monkeypatch.setattr(runner, "_restore", lambda _p, _w: False)
    outcome, _ = m.perform(runner)
    assert outcome.error and outcome.error.endswith(BROKEN) and not outcome.rolled_back


def test_a_step_past_its_time_fails(tmp_path: Path) -> None:
    m = Machine(tmp_path)

    def slow(argv: list[str], extra: Mapping[str, str], timeout: float, cwd: Path) -> tuple[int, str]:
        if "download" in argv:
            raise subprocess.TimeoutExpired(argv, timeout)
        return m.run(argv, extra, timeout, cwd)

    outcome, _ = m.perform(Runner(run=slow, digests=lambda _v: {}))
    assert outcome.error == "downloading took longer than 300 s"


def test_pypi_digests_are_read_per_wheel() -> None:
    data = {
        "urls": [
            {"filename": WHEEL, "digests": {"sha256": "ABC"}},
            {"filename": "x.tar.gz", "digests": {"sha256": "d"}},
            "odd",
        ]
    }
    assert wheel_digests(data) == {WHEEL: "abc"}
    assert wheel_digests(None) == {}


# --- the service and the API --------------------------------------------------------------------


class Fakes:
    def __init__(self) -> None:
        self.restarts = 0
        self.outcome = Outcome()
        self.performed: list[str] = []

    def restart(self) -> None:
        self.restarts += 1

    def perform(
        self, install: Install, steps: Any, version: str, work: Path, phase: Callable[[RunState], None]
    ) -> Outcome:
        self.performed.append(version)
        for state in (RunState.FETCHING, RunState.INSTALLING, RunState.VERIFYING):
            phase(state)
        return self.outcome


def _installer(
    db: Database, tmp_path: Path, fakes: Fakes, clock: Clock, *, latest: str = NEW, installed: str = OLD,
    cannot: str | None = None, node: bool = False, source: bool = False,
) -> HubInstaller:  # fmt: skip
    releases = FakeReleases(pypi(**{OLD.replace(".", "_"): NOW - timedelta(days=1), latest.replace(".", "_"): NOW}))
    check = UpdateCheck(
        releases, SqliteKnownStore(db), lambda: True, _install(InstallKind.PIPX), installed=installed, clock=clock
    )
    check.tick()
    runner = Runner()
    runner.perform = fakes.perform  # type: ignore[method-assign]
    return HubInstaller(
        check, _install(InstallKind.PIPX), SqliteRunStore(db), tmp_path / "update", fakes.restart, AuditLog(db),
        lambda: Eligibility(None if cannot else "/bin/pipx", cannot), lambda: node, source, runner,
        installed=installed, clock=clock, spawn=lambda work: work(),
    )  # fmt: skip


@pytest.fixture
def db(tmp_path: Path) -> Database:
    database = Database(tmp_path / "db.sqlite")
    database.migrate()
    return database


def _audit(db: Database) -> list[tuple[str, str, str]]:
    with db.connect() as conn:
        rows = conn.execute("SELECT actor, action, detail FROM audit_log WHERE action LIKE 'update.%' ORDER BY id")
        return [(r["actor"], r["action"], r["detail"]) for r in rows]


def test_a_run_installs_then_restarts_and_the_new_process_says_it_is_done(db: Database, tmp_path: Path) -> None:
    fakes, clock = Fakes(), Clock()
    hub = _installer(db, tmp_path, fakes, clock)
    assert hub.available() is not None and hub.available().can_install  # type: ignore[union-attr]
    run = hub.start(NEW, "phone")
    assert (run.version, run.from_version, run.by) == (NEW, OLD, "phone")
    assert fakes.performed == [NEW] and fakes.restarts == 1
    assert hub.run().state == RunState.RESTARTING  # type: ignore[union-attr]
    with pytest.raises(Conflict, match="already running"):
        hub.start(NEW, "phone")
    after = _installer(db, tmp_path, Fakes(), clock, installed=NEW)  # the new process
    (tmp_path / "update" / run.id).mkdir(parents=True, exist_ok=True)
    after.settle()
    assert after.run().state == RunState.DONE and not (tmp_path / "update" / run.id).exists()  # type: ignore[union-attr]
    assert _audit(db) == [("phone", "update.install", f"{OLD} -> {NEW}"), ("phone", "update.done", NEW)]
    clock.now += timedelta(minutes=11)
    assert after.run() is None  # shown for a while


def test_started_again_on_the_old_version_is_a_failure(db: Database, tmp_path: Path) -> None:
    clock = Clock()
    hub = _installer(db, tmp_path, Fakes(), clock)
    hub.start(NEW, "phone")
    again = _installer(db, tmp_path, Fakes(), clock)
    again.settle()
    run = again.run()
    assert run and run.state == RunState.FAILED and run.error == f"started again, but runs {OLD}"


def test_a_failed_run_keeps_the_running_version_says_why_and_waits_a_minute(db: Database, tmp_path: Path) -> None:
    fakes, clock = Fakes(), Clock()
    fakes.outcome = Outcome("installing failed: no space", rolled_back=True)
    hub = _installer(db, tmp_path, fakes, clock)
    hub.start(NEW, "phone")
    run = hub.run()
    assert run and (run.state, run.error, run.rolled_back) == (RunState.FAILED, "installing failed: no space", True)
    assert fakes.restarts == 0 and (tmp_path / "update" / run.id).is_dir()  # kept to look at, a day
    with pytest.raises(Conflict, match="a minute"):
        hub.start(NEW, "phone")
    clock.now += timedelta(seconds=61)
    fakes.outcome = Outcome()
    hub.start(NEW, "phone")
    assert fakes.restarts == 1 and not (tmp_path / "update" / run.id).exists()  # an older run's folder goes


def test_a_failed_runs_folder_goes_after_a_day(db: Database, tmp_path: Path) -> None:
    fakes, clock = Fakes(), Clock()
    fakes.outcome = Outcome("nope")
    hub = _installer(db, tmp_path, fakes, clock)
    run = hub.start(NEW, "phone")
    hub.prune()
    assert (tmp_path / "update" / run.id).is_dir()
    clock.now += timedelta(days=1, seconds=1)
    hub.prune()
    assert not (tmp_path / "update" / run.id).exists() and hub.run() is None


def test_only_the_announced_newest_release_and_never_a_downgrade(db: Database, tmp_path: Path) -> None:
    clock = Clock()
    hub = _installer(db, tmp_path, Fakes(), clock)
    for wrong in ("0.1.199", OLD, "0.1.202", "latest", "0.1.201rc1"):
        with pytest.raises(Conflict, match="newest release now"):
            hub.start(wrong, "phone")
    current = _installer(db, tmp_path, Fakes(), clock, installed=NEW)
    with pytest.raises(Conflict, match="nothing to update"):
        current.start(NEW, "phone")
    assert current.available() is None


def test_who_and_where_may_not(db: Database, tmp_path: Path) -> None:
    clock = Clock()
    with pytest.raises(Conflict, match="update from the app"):  # a valid token: 409, never 403
        _installer(db, tmp_path, Fakes(), clock).start(NEW, CLI_TOKEN_NAME)
    with pytest.raises(Conflict, match="follows its hub"):
        _installer(db, tmp_path, Fakes(), clock, node=True).start(NEW, "phone")
    with pytest.raises(Conflict, match="source checkout"):
        _installer(db, tmp_path, Fakes(), clock, source=True).start(NEW, "phone")
    refused = _installer(db, tmp_path, Fakes(), clock, cannot="muxtower runs in a container here: rebuild the image")
    assert refused.available() and refused.available().cannot_install  # type: ignore[union-attr]
    with pytest.raises(Conflict, match="rebuild the image"):
        refused.start(NEW, "phone")
    assert _audit(db) == []


def test_a_run_the_daemon_died_during_is_a_failure(db: Database, tmp_path: Path) -> None:
    clock = Clock()
    store = SqliteRunStore(db)
    store.save(
        UpdateRun(id="abc", version=NEW, from_version=OLD, state=RunState.INSTALLING, started_at=NOW, by="phone")
    )
    hub = _installer(db, tmp_path, Fakes(), clock)
    hub.settle()
    assert hub.run().error == "the daemon stopped during the update"  # type: ignore[union-attr]


@pytest.fixture
def wired(make_app: Callable[..., FastAPI], tmp_path: Path) -> Iterator[tuple[FastAPI, Fakes]]:
    app = make_app()
    fakes = Fakes()
    app.state.hub_installer = _installer(app.state.feature_settings.db, tmp_path, fakes, Clock())
    app.state.update_check = app.state.hub_installer.check
    yield app, fakes


def test_the_api_any_paired_device_but_never_the_cli_a_session_or_a_node(wired: tuple[FastAPI, Fakes]) -> None:
    app, fakes = wired
    _, token = app.state.tokens.create("phone")
    phone = TestClient(app, headers={"Authorization": f"Bearer {token}"})
    state = phone.get("/v1/update").json()
    assert state["available"] == {
        "latest": NEW, "can_install": True, "cannot_install": None, "commands": ["the command"],
        "changes_url": "https://pypi.org/project/muxtower/#history",
    }  # fmt: skip
    assert state["notice"] is None  # a day old: no line, no dot; the button is there all the same
    cli = TestClient(app, headers={"Authorization": f"Bearer {app.state.tokens.extra[CLI_TOKEN_NAME]}"})
    assert cli.post("/v1/update/install", json={"version": NEW}).status_code == 409  # a valid token: no 403
    for other in ("session.abc.def", "a-node-token"):
        assert (
            TestClient(app, headers={"Authorization": f"Bearer {other}"})
            .post("/v1/update/install", json={"version": NEW})
            .status_code
            == 401
        )
    assert phone.post("/v1/update/install", json={"version": "0.1.199"}).status_code == 409
    started = phone.post("/v1/update/install", json={"version": NEW})
    assert started.status_code == 202 and started.json()["by"] == "phone" and fakes.restarts == 1
    assert phone.get("/v1/update").json()["run"]["state"] == "restarting"


# --- "Check for updates": asked now, from the app ------------------------------------------------------------


def _hub_asked_before_the_release(db: Database, tmp_path: Path, clock: Clock) -> tuple[HubInstaller, FakeReleases]:
    """A hub that looked on PyPI (its own daily look, nothing seeded) when only the installed release was out."""
    releases = FakeReleases(pypi(**{OLD.replace(".", "_"): NOW - timedelta(days=9)}))
    check = UpdateCheck(
        releases, SqliteKnownStore(db), lambda: True, _install(InstallKind.PIPX), installed=OLD, clock=clock
    )
    check.tick()
    runner = Runner()
    hub = HubInstaller(
        check, _install(InstallKind.PIPX), SqliteRunStore(db), tmp_path / "update", Fakes().restart, AuditLog(db),
        lambda: Eligibility("/bin/pipx", None), lambda: False, False, runner, installed=OLD, clock=clock,
        spawn=lambda work: work(),
    )  # fmt: skip
    return hub, releases


def test_check_now_asks_at_most_once_a_minute_and_the_day_goes_on(db: Database, tmp_path: Path) -> None:
    clock = Clock()
    hub, releases = _hub_asked_before_the_release(db, tmp_path, clock)
    check = hub.check
    assert releases.asked == ["pypi"]  # the daily look
    check.check_now()
    assert releases.asked == ["pypi"]  # inside the minute since that look: its answer stands
    clock.now = NOW + timedelta(seconds=59)
    check.check_now()
    assert releases.asked == ["pypi"]
    clock.now = NOW + timedelta(minutes=1)
    check.check_now()
    assert releases.asked == ["pypi", "pypi"]
    clock.now = NOW + timedelta(minutes=1, seconds=30)
    check.check_now()  # a second press: the last answer, nothing asked
    assert releases.asked == ["pypi", "pypi"]
    check.tick()  # the day's own look counts from the last ask
    assert releases.asked == ["pypi", "pypi"]
    clock.now = NOW + timedelta(days=1, minutes=1)
    check.tick()
    assert releases.asked == ["pypi", "pypi", "pypi"]


def test_check_now_says_when_pypi_could_not_be_reached(db: Database, tmp_path: Path) -> None:
    clock = Clock()
    hub, releases = _hub_asked_before_the_release(db, tmp_path, clock)
    clock.now = NOW + timedelta(minutes=5)
    releases.answer = Unavailable("pypi.org: ConnectError")
    hub.check.check_now()
    assert hub.check.checked() == (NOW + timedelta(minutes=5), NOW)  # asked now; answered at the daily look


def test_from_an_old_look_to_the_update_button_without_seeding_anything(
    make_app: Callable[..., FastAPI], tmp_path: Path
) -> None:
    app = make_app()
    clock = Clock()
    hub, releases = _hub_asked_before_the_release(app.state.feature_settings.db, tmp_path, clock)
    app.state.hub_installer, app.state.update_check = hub, hub.check
    _, token = app.state.tokens.create("phone")
    phone = TestClient(app, headers={"Authorization": f"Bearer {token}"})
    # Two hours on, the release is out; the hub's last look was before it.
    clock.now = NOW + timedelta(hours=2)
    releases.answer = pypi(
        **{OLD.replace(".", "_"): NOW - timedelta(days=9), NEW.replace(".", "_"): NOW + timedelta(hours=1)}
    )
    state = phone.get("/v1/update").json()
    assert state["available"] is None and state["stale"] is True  # the hub's page then checks
    hub.check.tick()  # the daily schedule alone would wait for tomorrow
    assert phone.get("/v1/update").json()["available"] is None
    checked = phone.post("/v1/update/check")
    assert checked.status_code == 200
    body = checked.json()
    assert body["available"]["latest"] == NEW and body["available"]["can_install"] is True  # at once
    assert body["stale"] is False and body["asked_at"] == body["answered_at"]
    assert phone.get("/v1/update").json()["available"]["latest"] == NEW


def test_check_now_any_paired_device_but_never_the_cli(wired: tuple[FastAPI, Fakes]) -> None:
    app, _ = wired
    cli = TestClient(app, headers={"Authorization": f"Bearer {app.state.tokens.extra[CLI_TOKEN_NAME]}"})
    assert cli.post("/v1/update/check").status_code == 409  # a valid token: no 403
    assert cli.get("/v1/update").status_code == 200  # reading stays open to it
    assert TestClient(app).post("/v1/update/check").status_code == 401


def test_no_mcp_tool_and_no_link_method_can_update() -> None:
    root = Path(__file__).resolve().parents[1] / "src" / "muxtower"
    for folder in ("mcp", "nodes"):
        for source in (root / folder).glob("*.py"):
            text = source.read_text()
            assert "hub_installer" not in text and "update/install" not in text, source


# --- the restart --------------------------------------------------------------------------------


def test_the_restart_stops_the_server_then_execs_once() -> None:
    execs: list[bool] = []
    stopped: list[bool] = []
    restarter = Restarter(exec_=execs.append, watchdog=3600)
    restarter.after_serve()
    assert execs == []  # a plain stop (Ctrl+C) is no restart
    restarter.bind(lambda: stopped.append(True))
    restarter.request()
    assert stopped == [True] and execs == []
    restarter.after_serve()
    restarter._overdue()  # the watchdog, late: nothing more
    assert execs == [True]


def test_the_watchdog_execs_only_when_the_graceful_stop_never_ended(caplog: pytest.LogCaptureFixture) -> None:
    execs: list[bool] = []
    restarter = Restarter(exec_=execs.append, watchdog=3600)
    restarter.bind(lambda: None)
    restarter.request()
    restarter._overdue()
    assert execs == [False] and "did not finish" in caplog.text
    restarter.after_serve()
    assert execs == [False]


def test_children_are_waited_for_then_stopped() -> None:
    alive = {11, 12}
    sent: list[tuple[int, int]] = []
    now = [0.0]

    def kill(pid: int, sig: int) -> None:
        sent.append((pid, sig))
        if pid == 11:
            alive.discard(11)  # it ends on SIGTERM; 12 does not

    def sleep(seconds: float) -> None:
        now[0] += seconds

    stopped = sweep_children(lambda: sorted(alive), kill, sleep, lambda: now[0])
    assert stopped == [11, 12]
    assert sent == [(11, signal.SIGTERM), (12, signal.SIGTERM), (12, signal.SIGKILL)]
    assert sweep_children(lambda: [], kill, sleep, lambda: now[0]) == []


def test_a_finished_child_is_not_waited_for_long() -> None:
    now = [0.0]
    calls = iter([[5], [5], []])
    assert (
        sweep_children(
            lambda: next(calls, []), lambda _p, _s: None, lambda s: now.__setitem__(0, now[0] + s), lambda: now[0]
        )
        == []
    )
    assert now[0] < 1


def test_run_store_survives_an_odd_row(db: Database) -> None:
    with db.connect() as conn:
        conn.execute("INSERT INTO update_run (id, data) VALUES (1, '{\"what\": 1}')")
    assert SqliteRunStore(db).load() is None
    when = datetime(2026, 12, 1, tzinfo=UTC)
    run = UpdateRun(id="x", version=NEW, from_version=OLD, state=RunState.DONE, started_at=when, by="phone")
    SqliteRunStore(db).save(run)
    assert SqliteRunStore(db).load() == run


def test_the_exec_is_the_same_process_starting_muxtower_again_with_its_arguments(tmp_path: Path) -> None:
    """For real, in a child: after the server "stopped", `muxtower <its arguments>` runs in its place, told it
    with an ignored SIGTERM before it."""
    script = (
        "import os, signal, sys\n"
        "from muxtower.infra.restart import Restarter\n"
        "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
        "sys.argv = ['muxtower', '--version']\n"
        "print('pid', os.getpid(), flush=True)\n"
        "r = Restarter(watchdog=3600)\n"
        "r.bind(lambda: None)\n"
        "r.request()\n"
        "r.after_serve()\n"
        "print('not reached')\n"
    )
    src = Path(__file__).resolve().parents[1] / "src"
    done = subprocess.run(  # noqa: S603 - this interpreter, a fixed script
        [sys.executable, "-c", script], capture_output=True, text=True, timeout=60, check=False,
        env={**os.environ, "PYTHONPATH": str(src)}, cwd=tmp_path,
    )  # fmt: skip
    assert done.returncode == 0, done.stderr
    assert done.stdout.startswith("pid ") and "not reached" not in done.stdout
    assert f"muxtower {muxtower.__version__}" in done.stdout.splitlines()[-1]


def test_a_step_past_its_time_is_killed_with_what_it_started(tmp_path: Path) -> None:
    from muxtower.updates.runner import run_command

    started = time.monotonic()
    with pytest.raises(subprocess.TimeoutExpired):
        run_command(["sh", "-c", "sleep 30 & sleep 30"], {}, 0.5, tmp_path)
    assert time.monotonic() - started < 10
    assert run_command(["sh", "-c", "echo $PIP_NO_INDEX; exit 3"], {"PIP_NO_INDEX": "1"}, 10, tmp_path) == (3, "1\n")


def test_across_file_systems_the_old_environment_comes_back_whole(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import muxtower.updates.runner as runner_module

    m = Machine(tmp_path)
    m.fail["install"] = (1, "nope")
    monkeypatch.setattr(runner_module, "same_device", lambda _w, _p: False)
    outcome, _ = m.perform(m.runner())
    assert outcome.rolled_back and m.version() == OLD
    assert sorted(p.name for p in m.prefix.parent.iterdir()) == ["muxtower"]  # nothing staged or set aside is left


def test_a_partial_copy_back_leaves_the_environment_as_the_install_left_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import muxtower.updates.runner as runner_module

    m = Machine(tmp_path)
    m.fail["install"] = (1, "nope")
    monkeypatch.setattr(runner_module, "same_device", lambda _w, _p: False)
    real = runner_module.shutil.copytree

    def half(src: Path, dst: Path, *args: Any, **kw: Any) -> Any:
        if str(dst).endswith(".update-restore"):
            Path(dst).mkdir()
            (Path(dst) / "half").write_text("")
            raise OSError("no space left on device")
        return real(src, dst, *args, **kw)

    monkeypatch.setattr(runner_module.shutil, "copytree", half)
    outcome, _ = m.perform(m.runner())
    assert outcome.error and outcome.error.endswith(BROKEN) and not outcome.rolled_back
    assert m.version() == "broken"  # whole, as the install left it: never half a copy
    assert sorted(p.name for p in m.prefix.parent.iterdir()) == ["muxtower"]


def test_the_way_back_by_hand_is_said_before_the_restart(
    db: Database, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    import muxtower.updates.runner as runner_module
    from muxtower.updates.runner import recovery

    prefix, work = tmp_path / "venvs" / "my env", tmp_path / "work"
    prefix.mkdir(parents=True)
    work.mkdir()
    assert recovery(prefix, work) == f"mv '{prefix}' '{prefix}.bad' && mv {work}/snapshot '{prefix}'"
    monkeypatch.setattr(runner_module, "same_device", lambda _w, _p: False)
    assert recovery(prefix, work) == f"mv '{prefix}' '{prefix}.bad' && cp -a {work}/snapshot '{prefix}'"
    monkeypatch.undo()
    fakes = Fakes()
    hub = _installer(db, tmp_path, fakes, Clock())
    with caplog.at_level("WARNING", logger="muxtower.updates"):
        run = hub.start(NEW, "phone")
    line = next(r for r in caplog.records if "does not come back" in r.getMessage())
    assert line.levelname == "WARNING" and f"{tmp_path / 'update' / run.id}/snapshot" in line.getMessage()
    assert fakes.restarts == 1


def test_a_venv_pipx_made_with_uv_is_fetched_and_pinned_through_uv(tmp_path: Path) -> None:
    from muxtower.updates.steps import pipx_backend

    venv, work = tmp_path / "pipx" / "venvs" / "muxtower", tmp_path / "run"
    venv.mkdir(parents=True)
    assert pipx_backend(venv) == "pip"  # no record: pipx before 1.17 knew only pip
    (venv / "pipx_metadata.json").write_text(json.dumps({"backend": "pip", "main_package": {}}))
    assert pipx_backend(venv) == "pip"
    (venv / "pipx_metadata.json").write_text(json.dumps({"backend": "uv", "main_package": {}}))
    assert pipx_backend(venv) == "uv"
    steps = plan(_install(InstallKind.PIPX, str(venv)), "/bin/pipx", NEW, work, environ={"UV_CONSTRAINT": "/etc/u.txt"})
    assert steps.fetch == ["/bin/pipx", "runpip", "muxtower", "install", "--refresh-package", "muxtower",
                           "--target", str(work / "stage"), f"muxtower=={NEW}"]  # fmt: skip
    assert steps.install == ["/bin/pipx", "upgrade", "muxtower"]
    pin = work / "pin.txt"
    assert steps.install_env["UV_OFFLINE"] == "1" and steps.install_env["UV_CONSTRAINT"] == f"/etc/u.txt {pin}"
    assert steps.install_env["PIP_CONSTRAINT"] == str(pin) and steps.check == [
        "/bin/pipx",
        "runpip",
        "muxtower",
        "check",
    ]
    assert steps.wheels is None  # uv checks each file against the index's own hashes


def test_the_tools_run_without_a_checkout_verbose_output_or_pipx_s_cooldown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for key in ("PYTHONPATH", "PIP_VERBOSE", "UV_VERBOSE", "PIPX_COOLDOWN"):
        monkeypatch.setenv(key, "1")
    code, out = run_command(
        [sys.executable, "-I", "-c", "import os; print(sorted(k for k in os.environ))"], {}, 10, tmp_path
    )
    assert code == 0
    for key in ("PYTHONPATH", "PIP_VERBOSE", "UV_VERBOSE", "PIPX_COOLDOWN"):
        assert f"'{key}'" not in out
    assert "'PIP_DISABLE_PIP_VERSION_CHECK'" in out


def test_a_venv_pipx_made_with_uv_needs_a_uv_pipx_can_find(tmp_path: Path) -> None:
    venv = tmp_path / "pipx" / "venvs" / "muxtower"
    venv.mkdir(parents=True)
    (venv / "pipx_metadata.json").write_text(json.dumps({"backend": "uv", "main_package": {}}))
    base: dict[str, Any] = dict(
        base_prefix="/usr", environ={}, exists=lambda _p: False, writable=lambda _p: True,
        pipx_at=lambda _p: (1, 17, 10), system="posix",
    )  # fmt: skip
    pipx_install = _install(InstallKind.PIPX, str(venv))

    def found(*names: str) -> Callable[[str], str | None]:
        return lambda name: f"/home/u/.local/bin/{name}" if name in names else None

    bundled = eligibility(pipx_install, find=found("pipx"), pipx_uv=lambda _p: "/pipx/venv/bin/uv", **base)
    assert bundled == Eligibility("/home/u/.local/bin/pipx", None)  # pipx brings its own
    off_path = eligibility(pipx_install, find=found("pipx", "uv"), pipx_uv=lambda _p: None, **base)
    assert off_path == Eligibility("/home/u/.local/bin/pipx", None, uv="/home/u/.local/bin/uv")
    none = eligibility(pipx_install, find=found("pipx"), pipx_uv=lambda _p: None, **base)
    assert none.tool is None and none.cannot == (
        "pipx made muxtower's environment with uv, and uv is not found: run `the command`"
    )
    steps = plan(pipx_install, off_path.tool, NEW, tmp_path / "run", environ={"PATH": "/usr/bin"}, uv=off_path.uv)
    # pipx looks for uv only on PATH: its folder is added, last (shadowing nothing), for every pipx step
    assert (
        steps.install_env["PATH"] == steps.fetch_env["PATH"] == steps.check_env["PATH"] == "/usr/bin:/home/u/.local/bin"
    )
    already = {"PATH": "/usr/bin:/home/u/.local/bin"}
    on_path = plan(pipx_install, off_path.tool, NEW, tmp_path / "run3", environ=already, uv=off_path.uv)
    for env in (on_path.install_env, on_path.fetch_env, on_path.check_env):
        assert "PATH" not in env  # already there: the daemon's own PATH stands
    pip_venv = plan(_install(InstallKind.PIPX), "/bin/pipx", NEW, tmp_path / "run2", environ={"PATH": "/usr/bin"})
    assert "PATH" not in pip_venv.install_env and "PATH" not in pip_venv.fetch_env


def test_pipx_s_own_uv_is_asked_of_its_interpreter(tmp_path: Path) -> None:
    from muxtower.updates.eligible import bundled_uv

    fake_uv = tmp_path / "uv"
    fake_uv.write_text("#!/bin/sh\n")
    fake_uv.chmod(0o755)
    py = tmp_path / "python"
    py.write_text(f"#!/bin/sh\necho {fake_uv}\n")  # stands for pipx's interpreter answering `uv.find_uv_bin()`
    py.chmod(0o755)
    pipx = tmp_path / "pipx"
    pipx.write_text(f"#!{py}\nimport pipx\n")
    assert bundled_uv(str(pipx)) == str(fake_uv)
    py.write_text("#!/bin/sh\nexit 1\n")  # an interpreter without the uv package
    assert bundled_uv(str(pipx)) is None
    assert bundled_uv(str(tmp_path / "missing")) is None


# --- How it starts itself again (`infra/restart.self_command`) ----------------------------------------------


def _script(path: Path, text: str = "#!/opt/venv/bin/python\nfrom muxtower.cli.main import main\nmain()\n") -> Path:
    path.write_text(text)
    path.chmod(0o755)
    return path


def test_started_by_its_console_script_it_starts_itself_again_by_it(tmp_path: Path) -> None:
    """After an update it was `python -m muxtower serve` (named "python"): pipx and uv keep `bin/muxtower` at
    the same path, so the same script, the same arguments."""
    script = _script(tmp_path / "muxtower")
    argv = self_command([str(script), "serve", "--port", "8741"], python="/opt/venv/bin/python")
    assert argv == [str(script), "serve", "--port", "8741"]


def test_otherwise_it_starts_itself_again_with_python_m(tmp_path: Path) -> None:
    py = "/opt/venv/bin/python"
    rest = ["serve", "--dev"]
    main = tmp_path / "__main__.py"  # what `python -m muxtower` leaves in argv[0]
    _script(main)
    assert self_command([str(main), *rest], python=py) == [py, "-m", "muxtower", *rest]
    assert self_command([str(tmp_path / "gone"), *rest], python=py) == [py, "-m", "muxtower", *rest]  # removed
    plain = tmp_path / "muxtower-plain"
    plain.write_text("#!/bin/sh\n")  # not executable
    assert self_command([str(plain), *rest], python=py) == [py, "-m", "muxtower", *rest]
    binary = _script(tmp_path / "muxtower-binary", "\x7fELF")  # not a script
    assert self_command([str(binary), *rest], python=py) == [py, "-m", "muxtower", *rest]
    assert self_command(["", *rest], python=py) == [py, "-m", "muxtower", *rest]
