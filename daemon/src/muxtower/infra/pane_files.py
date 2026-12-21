"""Fresh open files of one pane process, without falling back to system-wide tools."""

import os
from pathlib import Path

from muxtower.infra.libproc import libproc


def _updated_executable(folder: Path, name: str, expected: str) -> bool:
    """A running CLI can outlive an update that renamed and unlinked its executable."""
    prefix, suffix = expected + ".", ".old (deleted)"
    if not name.startswith(prefix) or not name.endswith(suffix):
        return False
    stamp = name[len(prefix) : -len(suffix)]
    # A literal " (deleted)" is legal in a filename. Verify the kernel's link count
    # and the original process name as well as the updater's nanosecond timestamp.
    return (
        len(stamp) == 19
        and stamp.isascii()
        and stamp.isdecimal()
        and (folder / "exe").stat().st_nlink == 0
        and (folder / "comm").read_bytes() == os.fsencode(expected) + b"\n"
    )


def pane_files(pid: int, binary: str, proc: Path) -> list[str] | None:
    """A fresh sample for the pane's own executable. Never use cached lsof or walk children."""
    if pid <= 0:
        return []
    expected = Path(binary).name
    if not proc.is_dir():
        kernel = libproc() if proc == Path("/proc") else None
        if not kernel:
            return []  # platform provides no process evidence; a validated hook can still identify it
        before = kernel.bsd(pid)
        if before is None:
            raise BlockingIOError
        if before[1] != expected:
            return None
        files = kernel.open_files(pid, strict=True)
        after = kernel.bsd(pid)
        if after is None:
            raise BlockingIOError
        if after != before:
            return None
        if files is None:
            raise BlockingIOError  # incomplete sample: preserve the hint and retry next observation
        return files

    folder = proc / str(pid)

    def identity() -> tuple[str, bytes]:
        ticks = (folder / "stat").read_bytes().rsplit(b")", 1)[1].split()[19]
        return os.readlink(folder / "exe"), ticks

    try:
        original = identity()
        name = Path(original[0]).name
        if name != expected and not _updated_executable(folder, name, expected):
            return None
        # A descriptor may disappear between enumeration and readlink. Resample the
        # whole set once, never turn a partial set into proof of a unique lock.
        for _ in range(2):
            try:
                paths = _descriptors(folder / "fd")
            except FileNotFoundError:
                if identity() != original:
                    return None
                continue
            return paths if identity() == original else None
        raise BlockingIOError
    except BlockingIOError:
        raise
    except (IndexError, OSError):
        return None


def _descriptors(folder: Path) -> list[str] | None:
    paths: list[str] = []
    with os.scandir(folder) as entries:
        for entry in entries:
            if len(paths) >= 1024:
                return None
            paths.append(os.readlink(entry.path))
    return paths
