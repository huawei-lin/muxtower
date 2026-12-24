"""The conversation log in the CLI's default home. A conversation is named by its public log, which clips long
fields (`<truncated N bytes>`); its lines are read from the whole log beside it, one row for one row."""

import os
import stat
from pathlib import Path
from typing import BinaryIO
from uuid import UUID

PUBLIC = "transcript.jsonl"
FULL = "transcript_full.jsonl"
LOGS = (".system_generated", "logs")


def default_home() -> Path:
    return Path.home() / ".gemini" / "antigravity-cli"


def safe_home() -> bool:
    root = default_home()
    return not root.parent.is_symlink() and not root.is_symlink()


def valid_id(value: str) -> bool:
    try:
        return isinstance(value, str) and len(value) == 36 and str(UUID(value)) == value
    except ValueError:
        return False


def conversation_id(path: str) -> str | None:
    file = Path(path)
    if file.parts[-3:] != (*LOGS, PUBLIC):
        return None
    cid = file.parent.parent.parent.name
    return cid if valid_id(cid) else None


def transcript(cid: object, reported: object) -> str | None:
    """Map a hook hint to the public file only. It may not have been created yet."""
    if not isinstance(cid, str) or not isinstance(reported, str) or "\x00" in reported or not valid_id(cid):
        return None
    try:
        path = Path(reported).expanduser() if reported.startswith("~/") else Path(reported)
        if path.name not in (PUBLIC, FULL) or ".." in path.parts:
            return None
        root = default_home()
        logs = root.joinpath("brain", cid, *LOGS)
        if not safe_home() or (path.parent != logs and path.parent != logs.resolve()):
            return None
        target = logs / PUBLIC
        for component in (root / "brain", logs.parent.parent, logs.parent, logs, target):
            if component.is_symlink():
                return None
        if target.exists():
            info = target.lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                return None
        return str(target)
    except (OSError, RuntimeError, ValueError):
        return None


def public_file(path: str) -> bool:
    if not path.endswith("/" + PUBLIC) or not transcript(conversation_id(path), path):
        return False
    try:
        info = os.stat(path, follow_symlinks=False)
        return stat.S_ISREG(info.st_mode) and info.st_nlink == 1
    except OSError:
        return False


def content_file(path: str) -> str:
    """The file a conversation's lines are read from: the whole log, while it is a plain file beside the public one."""
    if not public_file(path):
        return path
    full = os.path.join(os.path.dirname(path), FULL)
    try:
        info = os.stat(full, follow_symlinks=False)
    except OSError:
        return path
    return full if stat.S_ISREG(info.st_mode) and info.st_nlink == 1 else path


def open_content(path: str) -> BinaryIO:
    return open_public(path, os.path.basename(content_file(path)))


def open_public(path: str, name: str = PUBLIC) -> BinaryIO:
    """Recheck every component below the home on open, including on later appends."""
    cid = conversation_id(path)
    if not cid or not public_file(path):
        raise FileNotFoundError
    directory = os.open(Path.home(), os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in (*default_home().relative_to(Path.home()).parts, "brain", cid, *LOGS):
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory)
            os.close(directory)
            directory = child
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
    finally:
        os.close(directory)
    stream = os.fdopen(fd, "rb")
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        stream.close()
        raise FileNotFoundError
    return stream
