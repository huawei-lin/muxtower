"""Bind an inline image to its source record independently of where a transcript tail began."""

import os
from dataclasses import dataclass
from hashlib import sha256

from muxtower.errors import NotFound
from muxtower.sessions.inline import Finding, Inline
from muxtower.sessions.models import ConversationItem


@dataclass(frozen=True)
class FileVersion:
    path: str
    device: int
    inode: int
    size: int
    modified: int
    changed: int

    @classmethod
    def of(cls, path: str, st: os.stat_result) -> "FileVersion":
        return cls(path, st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)

    def continues(self, new: "FileVersion") -> bool:
        return self == new or (
            (self.path, self.device, self.inode) == (new.path, new.device, new.inode) and self.size < new.size
        )


def compatible(old: object, new: object, identity: str | None) -> bool:
    """An append cannot change an already content-bound image. Bare ordinals have no such guarantee."""
    if identity is not None and isinstance(old, FileVersion) and isinstance(new, FileVersion):
        return old.continues(new)
    return old == new


def position(value: str, seq: int, index: int) -> int:
    if len(value) <= 87 and 0 < seq < 2**53 and 0 <= index < 2**31:
        version, _, rest = value.partition(".")
        offset, _, digest = rest.partition(".")
        if (
            version == "v1"
            and offset.isascii()
            and offset.isdecimal()
            and int(offset) < 2**63
            and len(digest) == 64
            and all(c in "0123456789abcdef" for c in digest)
        ):
            return int(offset)
    raise NotFound("invalid inline image reference")


class LocatedImages(Finding):
    """Only conversation and media reads track positions. Keep small call fingerprints until
    the result arrives, never the raw lines or image data. Input lines exclude the LF separator."""

    byte_offset: int | None = None

    def __init__(self) -> None:
        self.origins: dict[int, tuple[int, bytes]] = {}

    def remember(self, seq: int, offset: int | None, line: bytes) -> None:
        if offset is not None:
            self.origins[seq] = offset, sha256(line).digest()

    def _inline(self, item: ConversationItem | None, seq: int, images: list[Inline]) -> ConversationItem | None:
        result = super()._inline(item, seq, images)
        if result is not None and images and seq in self.origins:
            offset, record = self.origins[seq]
            for ref in result.media:
                if ref.index is None:
                    continue
                mime, data = images[ref.index]
                digest = sha256(f"inline-v1:{offset}:{seq}:{ref.index}:".encode())
                digest.update(record)
                digest.update(sha256(mime.encode(errors="surrogatepass")).digest())
                digest.update(data.encode(errors="surrogatepass"))
                ref.inline_id = f"v1.{offset}.{digest.hexdigest()}"
        return result
