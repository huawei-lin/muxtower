"""User inputs common to the app-server and the rollout."""

import logging
import re
import unicodedata
from typing import Any

from muxtower.sessions.images import shown_images
from muxtower.sessions.models import ConversationItem, ConversationItemKind, MediaKind, MediaRef, MediaSource

logger = logging.getLogger(__name__)


class Prompts:
    def __init__(self) -> None:
        self._reported: set[str] = set()

    def item(self, seq: int, content: Any, *, inline: bool = False) -> ConversationItem:
        blocks = [p for p in content if isinstance(p, dict)] if isinstance(content, list) else []
        paths = [
            path
            for block in blocks
            if block.get("type") in ("localImage", "local_image")
            and isinstance(path := block.get("path"), str)
            and path in shown_images("prompt", None, path)
        ]
        text = self._text(blocks, media=inline or bool(paths))
        item = ConversationItem(seq=seq, kind=ConversationItemKind.PROMPT, text=text)
        for path in paths:
            if path not in item.images:
                item.images.append(path)
                item.media.append(MediaRef(source=MediaSource.FILE, kind=MediaKind.IMAGE, path=path))
        return item

    def _text(self, blocks: list[dict[str, Any]], *, media: bool) -> str | None:
        texts = [
            text
            for p in blocks
            if p.get("type") in ("text", "Text", "input_text", None)
            and isinstance(text := p.get("text"), str)
            and any(not c.isspace() and unicodedata.category(c) not in ("Cf", "Cc") for c in text)
        ]
        if texts:
            return "\n".join(texts).strip()
        if media:
            return None
        for block in blocks or [{}]:
            kind = block.get("type")
            if not isinstance(kind, str) or not re.fullmatch("[a-zA-Z_][a-zA-Z0-9_-]{0,63}", kind):
                kind = "unknown"
            if kind not in self._reported:
                self._reported.add(kind)
                logger.warning("No renderable user input of type %s", kind)
        return "(no text)"
