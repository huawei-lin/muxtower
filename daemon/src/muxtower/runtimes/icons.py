"""A runtime's mark: the single-colour SVG its TOML names in `icon`, kept beside it. Checked once at load (a
plain `.svg` file name, at most MAX_BYTES, an `<svg>` root, no DOCTYPE), named by its content, served by that
name (`GET /v1/runtimes/icons/{id}`) and drawn by the app as a mask, never as markup. A node's marks reach its
hub with its hello (`Hello.icons`), checked again there. A bad one is no mark (the app's generic one), logged."""

import hashlib
import logging
import threading
from dataclasses import dataclass
from importlib.resources.abc import Traversable
from pathlib import Path
from xml.parsers import expat

logger = logging.getLogger("muxtower.runtimes")

MAX_BYTES = 32 * 1024
SVG_ROOT = "http://www.w3.org/2000/svg svg"  # its namespace and name, as expat says them
ID_CHARS = 32  # of the content's sha256, in hex


@dataclass(frozen=True)
class Icon:
    id: str
    svg: bytes


def checked_icon(svg: bytes, where: str) -> Icon | None:
    """`svg` as a mark, or None (logged with `where`) when it is not one: too large, not UTF-8, a DOCTYPE (no
    entities to expand), or not an SVG document."""
    if len(svg) > MAX_BYTES:
        logger.error("ignoring icon %s: larger than %d bytes", where, MAX_BYTES)
        return None
    try:
        text = svg.decode("utf-8")
    except UnicodeDecodeError:
        logger.error("ignoring icon %s: not UTF-8", where)
        return None
    if "<!doctype" in text.lower() or "<!entity" in text.lower():
        logger.error("ignoring icon %s: a DOCTYPE or ENTITY is not allowed", where)
        return None
    try:
        root = _root(text)
    except (expat.ExpatError, ValueError):
        logger.error("ignoring icon %s: not XML without a DOCTYPE", where)
        return None
    if root != SVG_ROOT:
        logger.error("ignoring icon %s: its root is not an <svg> in the SVG namespace", where)
        return None
    return Icon(hashlib.sha256(svg).hexdigest()[:ID_CHARS], svg)


def _root(text: str) -> str | None:
    """The name of a document's root element ("namespace name"); a DOCTYPE is refused (ValueError), so no
    entity is ever declared, let alone expanded."""
    roots: list[str] = []

    def doctype(*_: object) -> None:
        raise ValueError("a DOCTYPE")

    def start(name: str, _: object) -> None:
        if not roots:
            roots.append(name)

    parser = expat.ParserCreate(namespace_separator=" ")
    parser.StartDoctypeDeclHandler = doctype
    parser.EntityDeclHandler = doctype
    parser.StartElementHandler = start
    parser.Parse(text, True)
    return roots[0] if roots else None


def read_icon(directory: Path | Traversable, name: object, runtime_file: str) -> Icon | None:
    """The mark a runtime file names (`icon = "<file>.svg"`), read from the file's own folder; None, logged,
    when it names none that can be used."""
    where = f"{name!r} of runtime file {runtime_file}"
    if not isinstance(name, str) or not name.endswith(".svg") or name.startswith(".") or "/" in name or "\\" in name:
        logger.error("ignoring icon %s: a file name ending in .svg, beside the runtime file", where)
        return None
    entry = directory / name
    try:
        if not entry.is_file():
            logger.error("ignoring icon %s: no such file", where)
            return None
        svg = entry.read_bytes()
    except OSError as exc:
        logger.error("ignoring icon %s: %s", where, exc)
        return None
    return checked_icon(svg, where)


class RuntimeIcons:
    """The marks this daemon can serve, by id: its own runtimes', and, on a hub, its nodes'."""

    def __init__(self, icons: list[Icon] | None = None) -> None:
        self._lock = threading.Lock()
        self._icons: dict[str, bytes] = {}
        for icon in icons or []:
            self.add(icon)

    def add(self, icon: Icon) -> None:
        with self._lock:
            self._icons[icon.id] = icon.svg

    def get(self, icon_id: str) -> bytes | None:
        with self._lock:
            return self._icons.get(icon_id)
