"""The only downloadable marks. Neither a runtime file nor a request can add a source."""

import hashlib
import logging
import tomllib
from importlib import resources
from types import MappingProxyType
from typing import Literal

from pydantic import BaseModel, Field

from muxtower.runtimes.icons import Icon, checked_icon

logger = logging.getLogger("muxtower.runtimes")


class Source(BaseModel, frozen=True, extra="forbid"):
    url: str = Field(pattern=r"^https://cdn\.jsdelivr\.net/npm/@lobehub/icons-static-svg@1\.107\.0/icons/[a-z-]+\.svg$")
    sha256: str = Field(pattern="^[a-f0-9]{64}$")
    presentation: Literal["color", "mask"]

    def verified(self, data: bytes) -> Icon:
        # Only these exact bytes may use features outside the legacy static subset.
        if hashlib.sha256(data).hexdigest() != self.sha256:
            raise ValueError("unexpected vendor mark")
        icon = checked_icon(data, "vendor mark")
        if icon is None:
            raise ValueError("invalid SVG")
        return icon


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
