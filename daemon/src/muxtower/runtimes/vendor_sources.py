"""The only downloadable marks. Neither a runtime file nor a request can add a source."""

import hashlib
import logging
import tomllib
from importlib import resources
from types import MappingProxyType
from typing import Annotated, Literal

from pydantic import BaseModel, Field

from muxtower.runtimes.icons import Icon, checked_icon

logger = logging.getLogger("muxtower.runtimes")


Digest = Annotated[str, Field(pattern="^[a-f0-9]{64}$")]


class Source(BaseModel, frozen=True, extra="forbid"):
    url: str = Field(pattern=r"^https://cdn\.jsdelivr\.net/npm/@lobehub/icons-static-svg@1\.107\.0/icons/[a-z-]+\.svg$")
    sha256: Digest
    foreground_sha256: Digest | None = None
    legacy_color_sha256: Digest | None = None
    presentation: Literal["color", "mask"]

    def verified(self, data: bytes) -> Icon:
        # Only these exact bytes may use features outside the legacy static subset.
        if hashlib.sha256(data).hexdigest() != self.sha256:
            raise ValueError("unexpected vendor mark")
        icon = checked_icon(data, "vendor mark")
        if icon is None:
            raise ValueError("invalid SVG")
        return icon

    def display(self, data: bytes) -> Icon:
        """Keep the downloaded original and give its optional foreground a separate cache ID."""
        original = self.verified(data)
        if self.foreground_sha256 is None:
            return original
        foreground = _foreground(data)
        if foreground and hashlib.sha256(foreground).hexdigest() == self.foreground_sha256:
            if icon := checked_icon(foreground, "vendor foreground"):
                return icon
        logger.warning("unexpected vendor display copy; using the verified original")
        return original


def _foreground(data: bytes) -> bytes | None:
    """One pinned two-path composition. Only the first path paints the backing."""
    view = b'viewBox="0 0 24 24"'
    if data.count(view) != 1 or data.count(b"</title>") != 1 or data.count(b"</path>") != 2:
        return None
    header, title_end, layers = data.partition(b"</title>")
    backing, _, artwork = layers.partition(b"</path>")
    if view not in header or not backing.startswith(b"<path ") or not artwork.startswith(b"<path "):
        return None
    return header.replace(view, b'viewBox="2 2 20 20"') + title_end + artwork


def _sources() -> dict[str, Source]:
    try:
        manifest = resources.files("muxtower.runtimes") / "vendors.toml"
        entries = tomllib.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        logger.warning("cannot read vendor mark manifest")
        return {}
    sources = {}
    for name, entry in entries.items():
        try:
            sources[name] = Source.model_validate(entry)
        except ValueError:
            logger.warning("ignoring invalid vendor mark manifest entry for %s", name)
    return sources


SOURCES = MappingProxyType(_sources())
