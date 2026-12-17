"""The images and videos a conversation shows: files an agent looked at or sent the owner (Claude Code's Read and
SendUserFile, Codex's view_image), and paths to image and video files in what the agent and the owner wrote
(`sessions/media.py` serves them). A client shows them under the item; the daemon hands out only those
(`SessionDirectory.image`, `.media_info`), so no other file of the machine can be read through it. Another tool's
input is not among them (a shell command's paths, a file written): it names files it works on, not pictures to
look at."""

import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from muxtower.errors import Conflict, Invalid, NotFound

MEDIA_TYPES = {
    ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif", ".webp": "image/webp",
}  # fmt: skip
VIDEO_SUFFIXES = (".mp4", ".webm")
MAX_BYTES = 10 * 1024 * 1024  # a screenshot is far less; a node sends it base64 in one frame (16 MB)
IMAGE_TOOLS = frozenset({"Read", "SendUserFile", "view_image", "read_file"})
_EXT = r"(?:png|jpe?g|gif|webp|avif|mp4|webm)"
# A path ending in an image or video extension: absolute, from the home folder (~/), or relative with a folder in
# it (./a.png, out/a.png), set off from a name around it (Chinese text right before or after it, or punctuation,
# does). No spaces, quotes, brackets or colons inside, so a URL is never one. Found in steps (`_paths`), each linear:
# as one pattern it read on to the end of a long word (base64) from every place in it a path could start.
_RUN = re.compile(r"[^\s\"'`()<>\[\]{}|,;*?:]+")
_START = re.compile(r"(?<![A-Za-z0-9_/.~:@%-])(?:(~/|\.{1,2}/|/)|[A-Za-z0-9_.~/])", re.IGNORECASE)
_ENDING = re.compile(rf"\.{_EXT}(?![A-Za-z0-9_.-])", re.IGNORECASE)
# Markdown's image: ![alt](path) or ![alt](<path>), where a bare name is a path too.
_MARKDOWN = re.compile(rf"!\[[^\[\]\n]*\]\(\s*<?([^()\s<>]+\.{_EXT})>?(?:\s+\"[^\"]*\")?\s*\)", re.IGNORECASE)
# A local file:// URI pointing to an image or video (e.g. file:///srv/out/chart.png).
_FILE_URI = re.compile(rf"file://(/[^()\s<>\"'`\[\]{{}}|,;*?:]+\.{_EXT})(?![A-Za-z0-9_.-])", re.IGNORECASE)


def _local_markdown_target(target: str) -> str | None:
    """A Markdown image target as a local path, or None for web/data URLs."""
    if target[:8].lower() == "file:///":
        path = target[7:]
        return path if ":" not in path else None
    return target if ":" not in target else None


def _paths(text: str) -> Iterator[tuple[int, str]]:
    """Each path in the text and where it starts."""
    for run in _RUN.finditer(text):
        endings = [(m.start(), m.end()) for m in _ENDING.finditer(text, run.start(), run.end())]
        at, i = run.start(), 0  # only ever forward, in the text and in its endings
        while i < len(endings) and (start := _START.search(text, at, endings[-1][0])):
            while endings[i][0] <= start.start():
                i += 1
            # A name of at least one character before the ending, after "/", "./", "../" or "~/" when it can be.
            named = i
            while start[1] and named < len(endings) and endings[named][0] <= start.end(1):
                named += 1
            i = named if named < len(endings) else i
            at = endings[i][1]
            i += 1
            yield start.start(), text[start.start() : at]


def _norm_media_path(path: str) -> str:
    """Normalize a local media path for deduplication (strip `file://` prefix and leading `./`)."""
    p = path[7:] if path[:8].lower() == "file:///" else path
    while p.startswith("./"):
        p = p[2:]
    return p


def same_media_path(a: str, b: str) -> bool:
    """Whether two local paths name the same file (exact match after normalization, or a relative path that is
    a trailing path suffix of an absolute/`~/` path)."""
    na, nb = _norm_media_path(a), _norm_media_path(b)
    if na == nb:
        return True
    a_abs = na.startswith(("/", "~/"))
    b_abs = nb.startswith(("/", "~/"))
    if a_abs != b_abs:
        abs_p, rel_p = (na, nb) if a_abs else (nb, na)
        if rel_p and abs_p.endswith("/" + rel_p):
            return True
    return False


def dedupe_media_paths(paths: Iterable[str]) -> list[str]:
    """Deduplicate media paths in order of first appearance, preferring the absolute/`~/` spelling when both a
    relative and an absolute path point to the same file."""
    out: list[str] = []
    for path in paths:
        norm = _norm_media_path(path)
        matched = next((idx for idx, existing in enumerate(out) if same_media_path(existing, path)), None)
        if matched is None:
            out.append(path)
        elif norm.startswith(("/", "~/")) and not _norm_media_path(out[matched]).startswith(("/", "~/")):
            out[matched] = path
    return out


def shown_media(kind: str, tool_name: str | None, text: str | None) -> list[str]:
    """The image and video paths an item shows, as written, in the order it names them, each once: from what the
    owner and the agent wrote, and the files an image tool looked at or sent. Never another tool's input."""
    if not text or (kind == "tool" and tool_name not in IMAGE_TOOLS) or kind not in ("tool", "prompt", "reply"):
        return []
    found = [(m.start(1), p) for m in _MARKDOWN.finditer(text) if (p := _local_markdown_target(m.group(1))) is not None]
    found += [(m.start(1), m.group(1)) for m in _FILE_URI.finditer(text)]
    found += [(start, path) for start, path in _paths(text) if "/" in path]
    return dedupe_media_paths(path for _, path in sorted(found))


def is_video(path: str) -> bool:
    return path.lower().endswith(VIDEO_SUFFIXES)


def shown_images(kind: str, tool_name: str | None, text: str | None) -> list[str]:
    """The absolute image paths an item shows (older apps: `ConversationItem.images`)."""
    return [
        p for p in shown_media(kind, tool_name, text) if p.startswith("/") and p.lower().endswith(tuple(MEDIA_TYPES))
    ]


@dataclass(frozen=True)
class ImageFile:
    media_type: str
    data: bytes


def read_image(path: str) -> ImageFile:
    file = Path(path)
    media_type = MEDIA_TYPES.get(file.suffix.lower())
    if media_type is None or not file.is_absolute():
        raise Invalid("not an image file's path")
    try:
        if not file.is_file():
            raise NotFound("no such image")
        if file.stat().st_size > MAX_BYTES:
            raise Conflict(f"the image is larger than {MAX_BYTES // (1024 * 1024)} MB")
        return ImageFile(media_type, file.read_bytes())
    except OSError as exc:
        raise NotFound("the image cannot be read") from exc


class Shows(Protocol):
    images: list[str]


def read_shown(path: str, items: Iterable[Shows], here: bool) -> ImageFile:
    """`path`, if one of the conversation's items shows it and its agent runs on this machine (`here`)."""
    if not any(path in item.images for item in items):
        raise NotFound("the conversation shows no such image")
    if not here:
        raise Conflict("the image is on the machine the session runs on, which is not this one")
    return read_image(path)
