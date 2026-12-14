"""Which git repository a folder lies in, read by hand as plain files: no git runs in a folder muxtower has not
trusted, so nothing its repository's config names (a filesystem monitor, hooks) can run.

The folder's repository is its first `.git` going up, never across a mount (as git stops there). A `.git`
directory is a repository's own; a `.git` file (`gitdir: <path>`) is a linked worktree's, whose git dir must
name that file back (`gitdir`), so a `.git` file written to point into another repository (or a submodule's,
which has no such back-link) is no repository here. Anything odd (a link, more than one line, too long, a
missing piece) is no repository either: then muxtower trusts nothing, and the owner answers."""

import os
import stat
from dataclasses import dataclass

GIT_FILE_BYTES = 4096


@dataclass(frozen=True)
class Repository:
    worktree: str  # the folder holding its `.git` (real path)
    git_dir: str  # its own git dir: `.git`, or the linked worktree's under the common dir
    common_dir: str  # what all its worktrees share: one repository, wherever each worktree is


def _line(path: str) -> str | None:
    """A git pointer file's one line, read without following a link; None when odd."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError:
        return None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return None
        data = os.read(fd, GIT_FILE_BYTES + 1)
    finally:
        os.close(fd)
    try:
        text = data.decode()
    except UnicodeDecodeError:
        return None
    if len(data) > GIT_FILE_BYTES or "\0" in text or len(text.rstrip("\n").splitlines()) != 1:
        return None
    return text.rstrip("\n").strip() or None


def _is_git_dir(path: str) -> bool:
    return os.path.isdir(path) and os.path.isfile(os.path.join(path, "HEAD"))


def _linked(worktree: str, dot_git: str) -> Repository | None:
    line = _line(dot_git)
    if line is None or not line.startswith("gitdir: "):
        return None
    git_dir = os.path.realpath(os.path.join(worktree, line.removeprefix("gitdir: ").strip()))
    back = _line(os.path.join(git_dir, "gitdir"))  # what the git dir says its worktree's .git file is
    common = _line(os.path.join(git_dir, "commondir"))
    if not _is_git_dir(git_dir) or back is None or common is None:
        return None
    if os.path.realpath(os.path.join(git_dir, back)) != os.path.realpath(dot_git):
        return None
    common_dir = os.path.realpath(os.path.join(git_dir, common))
    return Repository(worktree, git_dir, common_dir) if _is_git_dir(common_dir) else None


def repository_of(folder: str) -> Repository | None:
    """Blocking (reads a few small files). The repository `folder` lies in, or None."""
    here = os.path.realpath(folder)
    try:
        device = os.stat(here).st_dev
    except OSError:
        return None
    for _ in range(256):  # a path has fewer levels than this
        try:
            if os.stat(here).st_dev != device:
                return None  # a mount boundary: git does not look past it either
            info = os.lstat(dot_git := os.path.join(here, ".git"))
        except FileNotFoundError:
            info = None
        except OSError:
            return None
        if info is not None:
            if stat.S_ISDIR(info.st_mode):
                # A main worktree's own git dir; one that names a common dir of its own is not one.
                if not _is_git_dir(dot_git) or os.path.lexists(os.path.join(dot_git, "commondir")):
                    return None
                return Repository(here, dot_git, dot_git)
            return _linked(here, dot_git) if stat.S_ISREG(info.st_mode) else None
        parent = os.path.dirname(here)
        if parent == here:
            return None
        here = parent
    return None


def at_or_above(path: str, home: str) -> bool:
    """Whether `path` is the home folder, `/`, or a folder above home: a repository there (dotfiles kept in git)
    would hold every folder under home."""
    path, home = os.path.realpath(path), os.path.realpath(home)
    return path in ("/", home) or home.startswith(path.rstrip("/") + "/")


def worktrees_of(common_dir: str) -> list[str] | None:
    """Blocking. Every worktree of a repository (real paths), as trusting it trusts them all: its main one, when it
    has one, and each linked one its git dir lists (`worktrees/<name>`). A linked one whose folder is gone (git
    would prune it) has nothing to run and is left out. None when one cannot be read as this repository's: then
    muxtower trusts nothing, and the owner answers."""
    found: list[str] = []
    if os.path.basename(common_dir) == ".git":
        main = os.path.dirname(common_dir)
        repo = repository_of(main)
        if repo is None or repo.worktree != main or repo.git_dir != common_dir:
            return None
        found.append(main)
    listed = os.path.join(common_dir, "worktrees")
    try:
        names = sorted(os.listdir(listed))
    except FileNotFoundError:
        names = []
    except OSError:
        return None
    for name in names:
        git_dir = os.path.join(listed, name)
        if not os.path.lexists(pointer := os.path.join(git_dir, "gitdir")):
            continue  # nothing says where it is: git prunes it
        line = _line(pointer)
        if line is None:
            return None
        dot_git = os.path.realpath(os.path.join(git_dir, line))
        if not os.path.lexists(dot_git):
            continue  # its folder is gone
        worktree = os.path.dirname(dot_git)
        repo = repository_of(worktree)
        if repo is None or repo.worktree != worktree or repo.git_dir != os.path.realpath(git_dir):
            return None
        found.append(worktree)
    return found
