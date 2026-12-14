"""What a folder makes its agent run once trusted, compared with a team folder of the same repository (the
runtime's `[trust]`, `TrustConfig`). The base of every comparison is the team folder's worktree, at the same path
from its root. Two scans:

- the folder's levels, from it up to its worktree's root: each settings file absent in both, or the same bytes;
  each directory (skills, hooks…) absent, or a subset of the team folder's (each of its files there, the same
  bytes);
- every [trust] item at any depth (not inside `.git`, nor a folder `prune` names, unless inside an item) of each
  worktree the trust covers: all of the repository's when trusting it trusts the whole repository, else the
  folder's own. Each item found must be at the same path in the team folder's worktree with the same bytes (a
  directory's files: each one); one the team folder's worktree does not have declines, as nothing vouches for it.

And no settings file compared may define a command (hooks, a helper, plugins, an MCP server's command) or
pre-approve one the runtime names (`allow_rules`): those run scripts this list does not cover, so the owner
answers.

Read safely: no link is followed (one anywhere on a path declines), only regular files and directories are
read, and at most MAX_BYTES in MAX_FILES files. Anything else declines (`Declined`, saying why): the owner
answers."""

import errno
import json
import os
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from muxtower.runtimes.spec import TrustConfig

MAX_BYTES = 1024 * 1024
MAX_FILES = 500
MAX_ENTRIES = 100_000  # names looked at in a scan at any depth
MAX_DEPTH = 64


class Declined(Exception):
    """Why muxtower leaves the trust to the owner (shown with the prompt)."""


class _Budget:
    def __init__(self) -> None:
        self.bytes = 0
        self.files = 0
        self.entries = 0

    def look(self) -> None:
        self.entries += 1
        if self.entries > MAX_ENTRIES:
            raise Declined(f"more to look through than muxtower reads ({MAX_ENTRIES} names)")

    def take(self, size: int) -> None:
        self.files += 1
        self.bytes += size
        if self.files > MAX_FILES or self.bytes > MAX_BYTES:
            raise Declined(f"more to compare than muxtower reads ({MAX_FILES} files, {MAX_BYTES // 1024} KiB)")


@contextmanager
def _dir(root: str, parts: list[str]) -> Iterator[int | None]:
    """The directory `root/parts…` open without following a link; None when it is not there."""
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in parts:
            try:
                nxt = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            except FileNotFoundError:
                os.close(fd)
                fd = -1
                break
            except OSError as exc:
                if exc.errno in (errno.ELOOP, errno.ENOTDIR):
                    raise Declined(f"{'/'.join(parts)}: a link or not a folder") from exc
                raise Declined(f"{'/'.join(parts)} cannot be read") from exc
            os.close(fd)
            fd = nxt
        yield fd if fd >= 0 else None
    finally:
        if fd >= 0:
            os.close(fd)


def _read(root: str, rel: str, budget: _Budget) -> bytes | None:
    """A regular file's bytes, or None when it is not there."""
    *parts, name = rel.split("/")
    with _dir(root, parts) as fd:
        if fd is None:
            return None
        try:
            info = os.stat(name, dir_fd=fd, follow_symlinks=False)
        except FileNotFoundError:
            return None
        except OSError as exc:
            raise Declined(f"{rel} cannot be read") from exc
        if not stat.S_ISREG(info.st_mode):
            raise Declined(f"{rel}: not a plain file")
        budget.take(info.st_size)
        try:
            file = os.open(name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=fd)
        except OSError as exc:
            raise Declined(f"{rel} cannot be read") from exc
        with os.fdopen(file, "rb") as f:
            data = f.read(MAX_BYTES + 1)
        if len(data) != info.st_size:
            raise Declined(f"{rel} changed while it was read")
        return data


def _files(root: str, rel: str, budget: _Budget) -> dict[str, bytes] | None:
    """Every file under the directory `rel`, by its path from `root`; None when it is not there."""
    found: dict[str, bytes] = {}
    with _dir(root, rel.split("/")) as fd:
        if fd is None:
            return None
        entries = os.listdir(fd)
    for name in sorted(entries):
        path = f"{rel}/{name}"
        *parts, last = path.split("/")
        with _dir(root, parts) as fd:
            info = os.stat(last, dir_fd=fd, follow_symlinks=False) if fd is not None else None
        if info is None:
            continue
        if stat.S_ISDIR(info.st_mode):
            found.update(_files(root, path, budget) or {})
        elif stat.S_ISREG(info.st_mode):
            data = _read(root, path, budget)
            if data is not None:
                found[path] = data
        else:
            raise Declined(f"{path}: a link or not a plain file")
    return found


def _commands(rel: str, data: bytes, trust: TrustConfig) -> None:
    """Declines when the settings file runs a command (or cannot be read as settings)."""
    try:
        settings: Any = json.loads(data.decode())
    except (UnicodeDecodeError, ValueError) as exc:
        raise Declined(f"{rel} cannot be read as settings") from exc
    if not isinstance(settings, dict):
        raise Declined(f"{rel} cannot be read as settings")
    for key, value in settings.items():
        named = any(key == k or (k.startswith("*") and key.endswith(k[1:])) for k in trust.command_keys)
        if named and value not in (None, False, "", [], {}):
            raise Declined(f"settings run commands: {rel} ({key})")
        if key in trust.server_keys and value not in (None, {}):
            servers = value.values() if isinstance(value, dict) else None
            if servers is None or any(not isinstance(s, dict) or "command" in s or "args" in s for s in servers):
                raise Declined(f"settings run commands: {rel} ({key})")
    if trust.allow_key and trust.allow_rules:
        allowed: Any = settings
        for key in trust.allow_key.split("."):
            allowed = allowed.get(key) if isinstance(allowed, dict) else None
        if allowed is not None and not isinstance(allowed, list):
            raise Declined(f"{rel} cannot be read as settings ({trust.allow_key})")
        for entry in allowed or []:
            if not isinstance(entry, str) or any(entry == r or entry.startswith(f"{r}(") for r in trust.allow_rules):
                raise Declined(f"settings pre-approve shell commands: {rel} ({entry})")


def _levels(folder: str, worktree: str) -> list[str]:
    """The folder's path from its worktree's root, and each folder between: "", "a", "a/b"."""
    rel = os.path.relpath(folder, worktree)
    if rel == ".":
        return [""]
    parts = rel.split(os.sep)
    if ".." in parts:
        raise Declined("the folder is not inside its repository's worktree")
    return ["", *("/".join(parts[: i + 1]) for i in range(len(parts)))]


def _parts(path: str) -> list[str]:
    return path.split("/")


def _inside(parts: list[str], trust: TrustConfig) -> bool:
    """Whether the path is inside one of the [trust] directories, at any depth."""
    for item in trust.directories:
        ip = _parts(item)
        if any(parts[k : k + len(ip)] == ip for k in range(len(parts) - len(ip))):
            return True
    return False


def _is_settings(parts: list[str], trust: TrustConfig) -> bool:
    return any(parts[-len(ip) :] == ip for ip in map(_parts, trust.settings))


def _touches(parts: list[str], trust: TrustConfig) -> bool:
    """Whether the path is, holds or lies in a [trust] item: a link or odd file there declines."""
    for ip in map(_parts, [*trust.settings, *trust.directories]):
        if any(parts[-k:] == ip[:k] for k in range(1, len(ip) + 1)):
            return True
    return _inside(parts, trust)


def _walk(root: str, trust: TrustConfig, budget: _Budget) -> tuple[list[str], list[str]]:
    """Every settings file, and every file inside a [trust] directory, at any depth under `root` (by path from
    it). No link is followed; a link or odd file where an item is declines; `.git` and pruned folders are not
    looked into (a pruned name inside an item is: a skill's own files)."""
    settings: list[str] = []
    inside: list[str] = []

    def visit(fd: int, parts: list[str]) -> None:
        if len(parts) > MAX_DEPTH:
            raise Declined(f"{'/'.join(parts)}: deeper than muxtower looks")
        try:
            names = sorted(os.listdir(fd))
        except OSError as exc:
            raise Declined(f"{'/'.join(parts) or root} cannot be read") from exc
        for name in names:
            budget.look()
            if name == ".git":
                continue
            path = [*parts, name]
            try:
                info = os.stat(name, dir_fd=fd, follow_symlinks=False)
            except FileNotFoundError:
                continue
            except OSError as exc:
                raise Declined(f"{'/'.join(path)} cannot be read") from exc
            if stat.S_ISDIR(info.st_mode):
                if name in trust.prune and not _inside(path, trust):
                    continue
                try:
                    child = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
                except OSError as exc:
                    raise Declined(f"{'/'.join(path)} cannot be read") from exc
                try:
                    visit(child, path)
                finally:
                    os.close(child)
            elif stat.S_ISREG(info.st_mode):
                if _is_settings(path, trust):
                    settings.append("/".join(path))
                elif _inside(path, trust):
                    inside.append("/".join(path))
            elif _touches(path, trust):
                raise Declined(f"{'/'.join(path)}: a link or not a plain file")

    top = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    try:
        visit(top, [])
    finally:
        os.close(top)
    return settings, inside


def _anywhere(worktrees: list[str], team_worktree: str, trust: TrustConfig, budget: _Budget) -> int:
    """Every [trust] item of each worktree, at any depth, against the team folder's worktree."""
    compared = 0
    for worktree in worktrees:
        own = worktree == team_worktree
        settings, inside = _walk(worktree, trust, budget)
        runs = set(settings)
        for rel in [*settings, *inside]:
            label = os.path.join(worktree, rel)
            mine = _read(worktree, rel, budget)
            if mine is None:
                continue  # gone since
            if not own:
                theirs = _read(team_worktree, rel, budget)
                if theirs is None:
                    raise Declined(f"{label}: the team folder's worktree has none to compare it with")
                if theirs != mine:
                    raise Declined(f"{label} differs from the team folder's")
            if rel in runs:
                _commands(label, mine, trust)
            compared += 1
    return compared


def compare(folder: str, worktree: str, team_worktree: str, trust: TrustConfig, worktrees: list[str]) -> int:
    """Blocking. How many items were compared, all as they should be; else Declined, naming what is not.
    `worktrees`: those the trust covers (the repository's, or the folder's own)."""
    budget, compared = _Budget(), 0
    for level in _levels(folder, worktree):
        for item in trust.settings:
            rel = f"{level}/{item}".lstrip("/")
            mine, theirs = _read(worktree, rel, budget), _read(team_worktree, rel, budget)
            if mine != theirs:
                raise Declined(f"{rel} differs from the team folder's")
            if mine is not None:
                _commands(rel, mine, trust)
                compared += 1
        for item in trust.directories:
            rel = f"{level}/{item}".lstrip("/")
            mine_files = _files(worktree, rel, budget)
            if mine_files is None:
                continue
            for path, data in mine_files.items():  # only these of the team's are read: a subset is fine
                if _read(team_worktree, path, budget) != data:
                    raise Declined(f"{path} differs from the team folder's")
            compared += 1
    return compared + _anywhere(worktrees, team_worktree, trust, budget)


def same_file(mine: str, theirs: str) -> bool:
    """Blocking: two small files outside a worktree (a worktree's own git config), both absent or the same."""
    budget = _Budget()

    def read(path: str) -> bytes | None:
        return _read(os.path.dirname(path) or "/", os.path.basename(path), budget)

    return read(mine) == read(theirs)
