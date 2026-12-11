"""Local files linked from a conversation (`[label](file:///...)` or `[label](path)`), served for in-app
preview and download (`file_reading.py`, `file_routes.py`).

Only paths linked in the session's conversation are served, only regular files (links followed; never a
directory, pipe or device), at most MAX_BYTES, and always with download/sandbox headers so the browser never
executes active content."""

import mimetypes
import os
import stat
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote

from muxtower.errors import Gone, Invalid, TooLarge

MAX_BYTES = 25 * 1024 * 1024
MAX_TARGET_LEN = 4096
DOWNLOAD_TYPE = "application/octet-stream"


@dataclass(frozen=True)
class SessionFileInfo:
    size: int
    name: str
    media_type: str


def _has_scheme(target: str) -> bool:
    """Whether `target` starts with a URI scheme like `https:`, `mailto:`, `javascript:`."""
    colon = target.find(":")
    if colon <= 0:
        return False
    first = target[0]
    if not first.isalpha():
        return False
    return all(ch.isalnum() or ch in "+.-" for ch in target[1:colon])


def _strip_query_fragment(target: str) -> str:
    for sep in ("#", "?"):
        idx = target.find(sep)
        if idx != -1:
            target = target[:idx]
    return target


def local_link_path(target: str) -> str | None:
    """Normalize a Markdown link target to a local path (`/...`, `~/...`, or relative), or None for web,
    anchor, protocol-relative, or other URI schemes."""
    raw = target.strip()
    if raw.startswith("<") and raw.endswith(">"):
        raw = raw[1:-1].strip()
    if not raw or raw.startswith(("#", "//")):
        return None
    if raw[:8].lower() == "file:///":
        path = unquote(_strip_query_fragment(raw[7:]))
        if not path.startswith("/") or "\x00" in path:
            return None
        return path
    if _has_scheme(raw):
        return None
    path = unquote(_strip_query_fragment(raw)).strip()
    if not path or "\x00" in path:
        return None
    return path


def _parse_destination(text: str, start: int, limit: int) -> tuple[str, int] | None:
    """Parse a Markdown inline link destination starting right after `](`. Returns (target, end_paren_index)."""
    n = min(len(text), limit)
    j = start
    while j < n and text[j] in " \t":
        j += 1
    if j >= n:
        return None
    if text[j] == "<":
        end = text.find(">", j + 1, n)
        if end == -1 or "\n" in text[j + 1 : end]:
            return None
        target = text[j + 1 : end]
        k = end + 1
    else:
        depth = 0
        k = j
        while k < n:
            ch = text[k]
            if ch in " \t\r\n":
                break
            if ch == "\\" and k + 1 < n:
                k += 2
                continue
            if ch == "(":
                depth += 1
                if depth > 8:
                    return None
            elif ch == ")":
                if depth == 0:
                    return text[j:k], k
                depth -= 1
            k += 1
        if depth != 0 or k == j:
            return None
        target = text[j:k]

    # After target (or `<target>`), allow optional whitespace and optional quoted title before `)`.
    while k < n and text[k] in " \t":
        k += 1
    if k < n and text[k] == ")":
        return target, k
    if k < n and text[k] in ('"', "'"):
        quote = text[k]
        k += 1
        while k < n and text[k] != quote:
            if text[k] == "\n":
                return None
            if text[k] == "\\" and k + 1 < n:
                k += 2
                continue
            k += 1
        if k >= n or text[k] != quote:
            return None
        k += 1
        while k < n and text[k] in " \t":
            k += 1
        if k < n and text[k] == ")":
            return target, k
    return None


def linked_files(text: str | None) -> list[str]:
    """Local file paths linked via Markdown `[label](target)` in `text` (excluding `![alt](target)` images),
    normalized and deduplicated in order of appearance. Strictly linear on adversarial input."""
    if not text or "](" not in text:
        return []
    n = len(text)
    found: list[str] = []
    seen: set[str] = set()
    brackets: list[bool] = []  # whether each open `[` was preceded by `!` (an image)
    next_close = text.find(")")
    if next_close == -1:
        return []

    i = 0
    while i < n:
        ch = text[i]
        if ch == "\\" and i + 1 < n:
            i += 2
            continue
        if ch == "[":
            brackets.append(i > 0 and text[i - 1] == "!")
            i += 1
            continue
        if ch == "]":
            is_image = brackets.pop() if brackets else False
            if not is_image and i + 1 < n and text[i + 1] == "(":
                dest_start = i + 2
                if next_close < dest_start:
                    next_close = text.find(")", dest_start)
                    if next_close == -1:
                        break
                if next_close - dest_start <= MAX_TARGET_LEN:
                    parsed = _parse_destination(text, dest_start, dest_start + MAX_TARGET_LEN + 1)
                    if parsed is not None:
                        target, end_paren = parsed
                        path = local_link_path(target)
                        if path is not None and path not in seen:
                            seen.add(path)
                            found.append(path)
                        i = end_paren + 1
                        continue
            i += 1
            continue
        i += 1
    return found


def _open_regular(path: Path) -> tuple[int, os.stat_result]:
    real = os.path.realpath(path)
    try:
        fd = os.open(real, os.O_RDONLY | os.O_NONBLOCK | getattr(os, "O_NOFOLLOW", 0))
    except FileNotFoundError:
        raise Gone("the file is no longer there") from None
    except OSError as exc:
        raise Invalid(f"the file cannot be read ({type(exc).__name__})") from None
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode):
        os.close(fd)
        raise Invalid("not a regular file")
    if info.st_size > MAX_BYTES:
        os.close(fd)
        raise TooLarge(f"larger than {MAX_BYTES // (1024 * 1024)} MB")
    return fd, info


def session_file_info(path: Path) -> SessionFileInfo:
    """Stat a regular file on disk: Gone when missing, Invalid when not a regular file, TooLarge past MAX_BYTES."""
    fd, info = _open_regular(path)
    os.close(fd)
    name = path.name or "file"
    media_type = mimetypes.guess_type(name, strict=False)[0] or DOWNLOAD_TYPE
    return SessionFileInfo(size=info.st_size, name=name, media_type=media_type)


def read_session_file_bytes(path: Path, offset: int, length: int) -> bytes:
    """Up to `length` bytes from `offset` of a regular file."""
    fd, _ = _open_regular(path)
    try:
        return os.pread(fd, max(0, min(length, MAX_BYTES)), max(0, offset))
    finally:
        os.close(fd)
