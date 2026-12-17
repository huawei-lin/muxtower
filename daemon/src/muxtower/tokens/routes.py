"""`GET /v1/sessions/{id}/usage`: a session's token usage in detail, read where it runs (a node's, on its node)."""

from typing import Annotated

from fastapi import APIRouter, Query, Request

from muxtower.auth.deps import CurrentDevice
from muxtower.sessions.directory import SessionDirectory
from muxtower.tokens.models import SessionUsage

router = APIRouter(prefix="/v1", tags=["sessions"])


@router.get("/sessions/{session_id}/usage")
def session_usage(
    session_id: str, request: Request, _: CurrentDevice,
    tz: Annotated[str | None, Query(description="the days' time zone (IANA); none: the owner's")] = None,
) -> SessionUsage:  # fmt: skip
    """Its context now, the last 7 days by kind, lifetime and current-conversation totals with an API-price
    estimate, its large cache rewrites and what was read. 404: none is read for it (its runtime reads no usage,
    or its machine's muxtower is older). 409: its node is offline. Token counts only, never plan usage."""
    directory: SessionDirectory = request.app.state.directory
    return directory.token_usage(session_id, tz)
