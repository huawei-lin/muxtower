"""Images inside a tool's result (a browser's screenshot, an image file Read), which have no file of their own.
The conversation lists only where each is (`MediaRef`: its item and place); the bytes stay in the transcript, and
are read from there again when asked (`found_in`), never kept with the conversation."""

from collections.abc import Iterable
from typing import Any

from muxtower.sessions.images import MEDIA_TYPES, is_video
from muxtower.sessions.models import ConversationItem, MediaKind, MediaRef, MediaSource

Inline = tuple[str, str]  # (media type as the block says, base64)


def _data_url(url: str) -> Inline | None:
    head, _, data = url.partition(",")
    if head.startswith("data:") and head.endswith(";base64") and data:
        return (head[5:].removesuffix(";base64"), data)
    return None


def inline_images(content: Any) -> list[Inline]:
    """The images in a prompt or tool result's content: Claude Code image blocks, Codex input_image / data URLs."""
    if not isinstance(content, list):
        return []
    found: list[Inline] = []
    for block in content:
        if isinstance(block, str):
            if parsed := _data_url(block):
                found.append(parsed)
            continue
        if not isinstance(block, dict):
            continue
        source = block.get("source")
        if block.get("type") == "image" and isinstance(source, dict) and source.get("type") == "base64":
            data, media_type = source.get("data"), source.get("media_type")
            if isinstance(data, str) and data:
                found.append((str(media_type or ""), data))
        elif block.get("type") in ("input_image", "image"):
            url = block.get("image_url") or block.get("url")
            if isinstance(url, str) and (parsed := _data_url(url)):
                found.append(parsed)
    return found


def with_files(item: ConversationItem, paths: Iterable[str]) -> ConversationItem:
    """Attaches local media file paths (e.g. user-uploaded or pasted images) to an item without losing existing refs."""
    existing_paths = {m.path for m in item.media if m.source == MediaSource.FILE and m.path}
    extra_refs: list[MediaRef] = []
    extra_images: list[str] = []
    for raw in paths:
        path = raw.strip()
        if not path or path in existing_paths:
            continue
        existing_paths.add(path)
        extra_refs.append(
            MediaRef(source=MediaSource.FILE, kind=MediaKind.VIDEO if is_video(path) else MediaKind.IMAGE, path=path)
        )
        if path.startswith("/") and path.lower().endswith(tuple(MEDIA_TYPES)) and path not in item.images:
            extra_images.append(path)
    if not extra_refs:
        return item
    return item.model_copy(update={"media": [*item.media, *extra_refs], "images": [*item.images, *extra_images]})


def with_inline(item: ConversationItem, images: list[Inline]) -> ConversationItem:
    refs = [
        MediaRef(source=MediaSource.INLINE, kind=MediaKind.IMAGE, index=i, media_type=media_type or None)
        for i, (media_type, _) in enumerate(images)
    ]
    files = [m for m in item.media if m.source == MediaSource.FILE]
    return item.model_copy(update={"media": files + refs})


class Finding:
    """Mixed into a builder: when `inline_for` is an item's seq, the images of that item's result are kept as it
    reads them (`inline_found`), and only those."""

    inline_for: int | None = None
    inline_found: list[Inline] | None = None

    def _inline(self, item: ConversationItem | None, seq: int, images: list[Inline]) -> ConversationItem | None:
        if item is None or not images:
            return item
        if seq == self.inline_for:
            self.inline_found = images
        return with_inline(item, images)
