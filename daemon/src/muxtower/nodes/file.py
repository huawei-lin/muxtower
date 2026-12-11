"""A local file linked in a node's session (`sessions/file_reading.py`): read on that node by the hub over the
link in pieces of the link's `file` method (`step`: stat, read with offset and length), so no frame is large
and the link's pings keep getting through."""

import base64
from typing import TYPE_CHECKING, Any

from muxtower.errors import Invalid, NotFound
from muxtower.nodes.shared import READ_BYTES
from muxtower.sessions.file_reading import FileReading
from muxtower.sessions.files import SessionFileInfo

if TYPE_CHECKING:
    from muxtower.nodes.source import NodeSource


def file_step(directory: FileReading, session_id: str, params: dict[str, Any]) -> Any:
    """Node side: one step the hub asks for."""
    path = str(params.get("path") or "")
    match params.get("step"):
        case "stat":
            info = directory.file_info(session_id, path)
            return {"size": info.size, "name": info.name, "media_type": info.media_type}
        case "read":
            offset, length = int(params.get("offset") or 0), min(int(params.get("length") or 0), READ_BYTES)
            return {"data": base64.b64encode(directory.read_session_file(session_id, path, offset, length)).decode()}
    raise Invalid(f"unknown file step {params.get('step')!r}")


def node_stat(nodes: "NodeSource", session_id: str, path: str) -> SessionFileInfo:
    """Hub side: stat a linked file on the node."""
    try:
        found = nodes.file_step(session_id, {"step": "stat", "path": path})
    except Invalid as exc:
        raise NotFound("the node cannot serve this file: update it") from exc
    return SessionFileInfo(int(found["size"]), str(found["name"]), str(found["media_type"]))


def node_read(nodes: "NodeSource", session_id: str, path: str, offset: int, length: int) -> bytes:
    """Hub side: up to `length` bytes from `offset`, asked for in pieces of at most READ_BYTES."""
    params = {"step": "read", "path": path, "offset": offset, "length": min(length, READ_BYTES)}
    return base64.b64decode(nodes.file_step(session_id, params)["data"])
