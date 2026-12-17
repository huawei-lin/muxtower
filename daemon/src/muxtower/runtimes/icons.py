"""A runtime's mark: the single-colour SVG its TOML names in `icon`, kept beside it, or the owner's
`marks/<runtime>.svg` over it (`read_marks`). Checked once at load (a
plain `.svg` file name, at most MAX_BYTES, an `<svg>` root, no DOCTYPE), named by its content, served by that
name (`GET /v1/runtimes/icons/{id}`). The app uses a mask for shapes and an image for downloaded logos,
never inline markup. A node's marks reach its
hub with its hello (`Hello.icons`), checked again there. A bad one is no mark (the app's generic one), logged."""

import hashlib
import logging
import os
import stat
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
    entities to expand), not an SVG document, or with active content (`_ACTIVE`): a node's come from another
    machine, and a mark is a shape, nothing more."""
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
    except Active as exc:
        logger.error("ignoring icon %s: %s", where, exc)
        return None
    except (expat.ExpatError, ValueError):
        logger.error("ignoring icon %s: not XML without a DOCTYPE", where)
        return None
    if root != SVG_ROOT:
        logger.error("ignoring icon %s: its root is not an <svg> in the SVG namespace", where)
        return None
    return Icon(hashlib.sha256(svg).hexdigest()[:ID_CHARS], svg)


class Active(ValueError):
    """Content a mark must not have: what it is."""


# Elements that run or embed something, by local name (any namespace).
_ACTIVE_ELEMENTS = frozenset({"script", "foreignObject"})


def _local(name: str) -> str:
    """ "namespace local" (as expat names with a separator) → "local"."""
    return name.rpartition(" ")[2]


def _refuse_active(name: str, attributes: dict[str, str]) -> None:
    """Active content (`Active`): a script or foreignObject element, an event handler (`on*`), or a link
    (`href`, `xlink:href`) to anything but a fragment of the mark itself ("#…")."""
    if _local(name) in _ACTIVE_ELEMENTS:
        raise Active(f"a <{_local(name)}> element")
    for attribute, value in attributes.items():
        local = _local(attribute)
        if local.lower().startswith("on"):
            raise Active(f"an event handler ({local})")
        if local == "href" and not value.strip().startswith("#"):
            raise Active("a link outside the mark")


def _root(text: str) -> str | None:
    """The name of a document's root element ("namespace name"), every element checked for active content
    (`Active`); a DOCTYPE is refused (ValueError), so no entity is ever declared, let alone expanded."""
    roots: list[str] = []

    def doctype(*_: object) -> None:
        raise ValueError("a DOCTYPE")

    def start(name: str, attributes: dict[str, str]) -> None:
        _refuse_active(name, attributes)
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
        if isinstance(entry, Path):  # the owner's folder (and the shipped one, installed as files)
            svg = _read_plain(entry)
            if svg is None:
                logger.error("ignoring icon %s: not a regular file (a symbolic link is not followed)", where)
                return None
        elif entry.is_file():  # shipped inside an archive
            svg = entry.read_bytes()
        else:
            raise FileNotFoundError
    except FileNotFoundError:
        logger.error("ignoring icon %s: no such file", where)
        return None
    except OSError as exc:
        logger.error("ignoring icon %s: %s", where, exc)
        return None
    return checked_icon(svg, where)


def read_marks(directory: Path, runtimes: set[str]) -> dict[str, Icon]:
    """The owner's marks folder (`~/.config/muxtower/marks/<runtime>.svg`): each file named for a runtime in
    `runtimes`, checked as a runtime file's mark is, by that runtime's name. Hidden files (".…") are passed
    over in silence; a visible file named for no runtime, a
    symbolic link (never followed: it could lead out of the folder), anything but a regular file, or a mark that
    cannot be used gives no mark, logged; the runtime keeps the one it had."""
    found: dict[str, Icon] = {}
    try:
        entries = sorted(directory.iterdir(), key=lambda e: e.name) if directory.is_dir() else []
    except OSError as exc:
        logger.error("ignoring the marks folder %s: %s", directory, exc)
        return found
    for entry in entries:
        if entry.name.startswith("."):  # an editor's or a file manager's (.DS_Store, .x.svg.swp): not the owner's
            continue
        runtime = entry.name.removesuffix(".svg")
        where = f"{entry.name!r} in the marks folder"
        if not entry.name.endswith(".svg") or runtime not in runtimes:
            logger.error("ignoring %s: not named <runtime>.svg for a runtime (%s)", where, ", ".join(sorted(runtimes)))
            continue
        try:
            svg = _read_plain(entry)
        except OSError as exc:
            logger.error("ignoring icon %s: %s", where, exc)
            continue
        if svg is None:
            logger.error("ignoring icon %s: not a regular file (a symbolic link is not followed)", where)
            continue
        if (icon := checked_icon(svg, where)) is not None:
            found[runtime] = icon
    return found


def _read_plain(path: Path) -> bytes | None:
    """A regular file's first MAX_BYTES + 1 bytes (enough for `checked_icon` to tell it is too large), never
    through a symbolic link; None when it is a link or not a regular file."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        if path.is_symlink():
            return None
        raise
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return None
        chunks: list[bytes] = []
        left = MAX_BYTES + 1
        while left > 0 and (chunk := os.read(fd, left)):
            chunks.append(chunk)
            left -= len(chunk)
        return b"".join(chunks)
    finally:
        os.close(fd)


NODE_ICONS = 32  # the most marks a hub keeps of one node (a node has a handful: one per runtime)


class RuntimeIcons:
    """The marks this daemon can serve, by id: its own runtimes', and, on a hub, each node's as its last hello
    gave them (replaced by the next, forgotten with the node)."""

    def __init__(self, icons: list[Icon] | None = None) -> None:
        self._lock = threading.Lock()
        self._own = {icon.id: icon.svg for icon in icons or []}
        self._nodes: dict[str, dict[str, bytes]] = {}

    def add(self, icon: Icon) -> None:
        with self._lock:
            self._own[icon.id] = icon.svg

    def replace(self, node: str, icons: list[Icon]) -> None:
        """A node's marks are these now, the first NODE_ICONS of them (more are dropped, logged)."""
        if len(icons) > NODE_ICONS:
            logger.warning("node %s sent %d marks: keeping the first %d", node, len(icons), NODE_ICONS)
        with self._lock:
            self._nodes[node] = {icon.id: icon.svg for icon in icons[:NODE_ICONS]}

    def forget(self, node: str) -> None:
        with self._lock:
            self._nodes.pop(node, None)

    def get(self, icon_id: str) -> bytes | None:
        with self._lock:
            if (svg := self._own.get(icon_id)) is not None:
                return svg
            return next((icons[icon_id] for icons in self._nodes.values() if icon_id in icons), None)
