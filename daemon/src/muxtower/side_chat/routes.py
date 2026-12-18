"""HTTP routes for per-session side chat."""

import asyncio
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response

from muxtower.auth.deps import CurrentDevice
from muxtower.infra.audit import AuditLog
from muxtower.side_chat.models import AskSideChat, SideChatReply, SideChatThread
from muxtower.side_chat.service import SideChatService

router = APIRouter(prefix="/v1/sessions/{session_id}/side-chat", tags=["side-chat"])


def _side_chat(request: Request) -> SideChatService:
    service: SideChatService = request.app.state.side_chat
    return service


def _audit(request: Request) -> AuditLog:
    audit: AuditLog = request.app.state.audit
    return audit


@router.get("")
async def get_side_chat(
    session_id: str,
    thread: str,
    _: CurrentDevice,
    side_chat: Annotated[SideChatService, Depends(_side_chat)],
) -> SideChatThread:
    """Returns the persisted side-chat messages for this session."""
    return await asyncio.to_thread(side_chat.thread, session_id, thread)


@router.post("")
async def ask_side_chat(
    session_id: str,
    thread: str,
    body: AskSideChat,
    device: CurrentDevice,
    side_chat: Annotated[SideChatService, Depends(_side_chat)],
    audit: Annotated[AuditLog, Depends(_audit)],
) -> SideChatReply:
    """Asks an out-of-band side-chat question using the session's runtime CLI and recent context."""
    reply = await asyncio.to_thread(side_chat.ask, session_id, thread, body)
    await asyncio.to_thread(audit.record, device.name, "side_chat:ask", session_id)
    return reply


@router.delete("", status_code=204)
async def clear_side_chat(
    session_id: str,
    thread: str,
    device: CurrentDevice,
    side_chat: Annotated[SideChatService, Depends(_side_chat)],
    audit: Annotated[AuditLog, Depends(_audit)],
) -> Response:
    """Clears the persisted side-chat history for this session."""
    await asyncio.to_thread(side_chat.clear, session_id, thread)
    await asyncio.to_thread(audit.record, device.name, "side_chat:clear", session_id)
    return Response(status_code=204)
