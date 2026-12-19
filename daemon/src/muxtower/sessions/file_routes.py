"""Local files linked in a session's conversation (`[label](file:///...)` or `[label](path)`), served from the
machine the session runs on. Always served as `application/octet-stream` with `Content-Disposition: attachment`,
`X-Content-Type-Options: nosniff`, and `Content-Security-Policy: sandbox; default-src 'none'` so browsers never
execute active content; the app previews safe text/Markdown in-app and offers download."""

import asyncio
from collections.abc import AsyncIterator
from urllib.parse import quote

from fastapi import APIRouter, Response
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel

from muxtower.auth.deps import CurrentDevice
from muxtower.sessions.files import DOWNLOAD_TYPE, MAX_BYTES
from muxtower.sessions.routes import Directory
from muxtower.shared.routes import PIECE_BYTES

router = APIRouter(prefix="/v1", tags=["sessions"])


class FileTooLarge(BaseModel):
    """Returned with 413 when a linked file exceeds the inline preview cap (`download=true` streams it)."""

    detail: str
    size: int
    max_bytes: int


@router.get(
    "/sessions/{session_id}/file",
    response_class=Response,
    responses={
        200: {"content": {DOWNLOAD_TYPE: {}}, "description": "the linked file"},
        400: {"description": "not a regular file, or cannot be read"},
        404: {"description": "the conversation links no such file"},
        409: {"description": "the session's machine cannot be reached now (a node whose link is down)"},
        410: {"description": "the file is no longer there"},
        413: {
            "model": FileTooLarge,
            "description": "larger than 25 MB for inline preview (pass download=true to download)",
        },
    },
)
async def get_session_file(
    session_id: str,
    path: str,
    _: CurrentDevice,
    directory: Directory,
    download: bool = False,
) -> Response:
    """A local file linked in the session's conversation, read from the machine the session runs on (proxied
    from its node when remote). Streamed in pieces; never cached long-term since agents may edit files.
    Inline previews reject files over 25 MB with 413 and file size metadata; `download=true` streams any size."""
    info = await asyncio.to_thread(directory.file_info, session_id, path)
    if not download and info.size > MAX_BYTES:
        return JSONResponse(
            status_code=413,
            content=FileTooLarge(
                detail=f"larger than {MAX_BYTES // (1024 * 1024)} MB",
                size=info.size,
                max_bytes=MAX_BYTES,
            ).model_dump(),
        )
    headers = {
        "Content-Disposition": f"attachment; filename*=UTF-8''{quote(info.name, safe='')}",
        "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": "sandbox; default-src 'none'",
        "Cache-Control": "private, no-store",
        "Content-Length": str(info.size),
    }

    async def pieces() -> AsyncIterator[bytes]:
        offset = 0
        while offset < info.size:
            length = min(PIECE_BYTES, info.size - offset)
            data = await asyncio.to_thread(directory.read_session_file, session_id, path, offset, length)
            if not data:
                return
            yield data
            offset += len(data)

    return StreamingResponse(pieces(), status_code=200, media_type=DOWNLOAD_TYPE, headers=headers)
