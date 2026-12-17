"""What project a folder belongs to, read from git on this machine: its origin remote (the same repository
cloned at other paths, or on other machines, is one project), else its repository's top folder (its
worktrees together), else the folder itself."""

import os
import re
import subprocess
import threading
import time
from collections.abc import Callable
from dataclasses import replace

from muxtower.teams.ports import Checkout

GIT_SECONDS = 3.0
CACHE_SECONDS = 120.0


# The folder is a session's, so its repository's config is not ours to trust: nothing it names is run. Hooks
# and the filesystem monitor (a command git may start on a read) are turned off on the command line, which
# outranks the repository's config, and the machine's system-wide config is not read.
SAFE_CONFIG = ("-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null")
SAFE_ENV = {"GIT_CONFIG_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0"}


def _git(cwd: str, *args: str) -> str | None:
    try:
        done = subprocess.run(  # noqa: S603 - argv list, no shell
            ["git", *SAFE_CONFIG, "-C", cwd, *args], capture_output=True, text=True, timeout=GIT_SECONDS,  # noqa: S607
            env={**os.environ, **SAFE_ENV},
        )  # fmt: skip
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout.strip() or None if done.returncode == 0 else None


def remote_name(url: str) -> str:
    """A remote as a project name: its path without host, scheme or .git (`owner/repo`), so the ssh and
    https forms of one repository are the same project."""
    path = re.sub(r"^[a-z+]+://[^/]+/|^[^@/]+@[^:]+:", "", url.strip()).rstrip("/").removesuffix(".git")
    return path.strip("/") or url


def project_of(repo: str | None, remote: str | None, cwd: str) -> Checkout:
    """The one rule a project is worked out by, wherever git was read: its origin remote (`owner/repo`), else
    its repository's main folder's name, else (in no repository) the folder's own name."""
    if repo:
        return Checkout(remote, "git remote") if remote else Checkout(_last(repo) or repo, "git root")
    return Checkout(_last(cwd) or cwd, "folder")


def _last(path: str) -> str:
    return re.split(r"[\\/]", path.rstrip("/\\"))[-1]


def checkout(cwd: str) -> Checkout:
    """Blocking (git). For a folder on this machine: the innermost repository it lies in (a submodule is
    its own), the worktree it is in, and the repository's main folder, which all its worktrees share."""
    if not os.path.isdir(cwd):
        return project_of(None, None, cwd)
    told = _git(
        cwd, "rev-parse", "--path-format=absolute", "--show-toplevel", "--git-common-dir", "--abbrev-ref", "HEAD"
    )
    if told is None or len(lines := told.splitlines()) < 3:
        return project_of(None, None, cwd)
    root, common, head = lines[0], lines[1], lines[2]
    # A worktree's common dir is its main folder's .git; a submodule's lies in its parent's .git/modules.
    repo = os.path.dirname(common) if common.endswith("/.git") else root
    branch = None if head == "HEAD" else head  # detached
    url = _git(cwd, "config", "--get", "remote.origin.url")
    remote = remote_name(url) if url else None
    return replace(project_of(repo, remote, cwd), root=root, branch=branch, repo=repo, remote=remote)


class CheckoutCache:
    """`checkout` per folder, read again after a while (a branch changes): every listing asks."""

    def __init__(self, read: Callable[[str], Checkout] = checkout, seconds: float = CACHE_SECONDS) -> None:
        self.read = read
        self.seconds = seconds
        self._lock = threading.Lock()
        self._known: dict[str, tuple[float, Checkout]] = {}

    def get(self, cwd: str) -> Checkout:
        """Blocking (git, when not known or old)."""
        with self._lock:
            known = self._known.get(cwd)
        if known is None or time.monotonic() - known[0] > self.seconds:
            known = (time.monotonic(), self.read(cwd))
            with self._lock:
                self._known[cwd] = known
        return known[1]
