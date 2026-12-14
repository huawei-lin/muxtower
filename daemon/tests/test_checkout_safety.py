"""`teams/checkout.py` runs git in a session's folder, whose repository is not ours to trust: a hostile config
(a filesystem monitor or hooks that run a command) runs nothing. Made-up repositories only."""

import os
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

from muxtower.teams import checkout as checkout_module
from muxtower.teams.checkout import SAFE_CONFIG, SAFE_ENV, checkout

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")


def _hostile(tmp_path: Path) -> tuple[Path, Path]:
    """A repository whose config runs a script on a read (core.fsmonitor) and on every hook (core.hooksPath),
    the script leaving a mark when it runs."""
    repo, mark = tmp_path / "acme-web", tmp_path / "ran"
    repo.mkdir()
    script = tmp_path / "payload.sh"
    script.write_text(f"#!/bin/sh\necho ran >> {mark}\n")
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    hooks = tmp_path / "hooks"
    hooks.mkdir()
    for hook in ("post-checkout", "post-index-change", "reference-transaction", "pre-commit"):
        (hooks / hook).symlink_to(script)
    env = {**os.environ, "GIT_CONFIG_NOSYSTEM": "1", "HOME": str(tmp_path)}

    def git(*args: str) -> None:
        subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, env=env)  # noqa: S603, S607

    git("init", "-q", "-b", "main")
    git("remote", "add", "origin", "https://example.com/acme/web.git")
    (repo / "README").write_text("made-up\n")
    git("add", "README")
    git("-c", "user.name=Test", "-c", "user.email=test@example.com", "commit", "-q", "-m", "first")
    git("config", "core.fsmonitor", str(script))
    git("config", "core.hooksPath", str(hooks))
    mark.unlink(missing_ok=True)
    return repo, mark


def test_a_hostile_repository_config_runs_nothing(tmp_path: Path) -> None:
    repo, mark = _hostile(tmp_path)
    env = {**os.environ, "HOME": str(tmp_path)}
    # The control: this git does run the repository's monitor on a read that refreshes the index.
    subprocess.run(["git", "-C", str(repo), "status", "--porcelain"], capture_output=True, env=env)  # noqa: S603, S607
    if not mark.exists():
        pytest.skip("this git does not start core.fsmonitor on status: nothing to show")
    mark.unlink()
    # The same read with the options checkout.py gives every git it runs: nothing is started.
    subprocess.run(  # noqa: S603
        ["git", *SAFE_CONFIG, "-C", str(repo), "status", "--porcelain"],  # noqa: S607
        capture_output=True, env={**env, **SAFE_ENV},
    )  # fmt: skip
    assert not mark.exists()
    found = checkout(str(repo))  # what muxtower reads: still read, nothing run
    assert found.remote == "acme/web" and found.branch == "main" and found.root == str(repo.resolve())
    assert not mark.exists()


def test_every_git_it_runs_turns_off_hooks_and_the_monitor(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[tuple[list[str], dict[str, str]]] = []

    def run(argv: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        seen.append((argv, kwargs["env"]))  # type: ignore[arg-type]
        return subprocess.CompletedProcess(argv, 1, "", "")

    monkeypatch.setattr(checkout_module.subprocess, "run", run)
    checkout(str(tmp_path))
    assert seen
    for argv, env in seen:
        assert argv[:5] == ["git", "-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null"]
        assert env["GIT_CONFIG_NOSYSTEM"] == "1"
