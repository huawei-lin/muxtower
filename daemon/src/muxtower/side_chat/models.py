"""API schemas for per-session side chat."""

from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, Field


class SideChatRole(StrEnum):
    USER = "user"
    ASSISTANT = "assistant"


class SideChatMessage(BaseModel):
    """One turn in a session's side chat."""

    id: str
    role: SideChatRole
    content: str
    quote: str | None = Field(default=None, description="selected text from the session attached to this question")
    created_at: datetime


class AskSideChat(BaseModel):
    """One question sent to a session's side chat, optionally anchored to selected text."""

    excerpt: bool = False
    question: str = Field(min_length=1, max_length=8000)
    quote: str | None = Field(default=None, max_length=4000)


class SideChatThread(BaseModel):
    """Persisted side chat history for one session, plus any in-flight question."""

    session_id: str
    messages: list[SideChatMessage]
    pending: AskSideChat | None = Field(
        default=None,
        description="question currently being answered for this session, if any",
    )


class SideChatReply(BaseModel):
    """The newly appended user question, assistant answer, and updated thread."""

    user_message: SideChatMessage
    assistant_message: SideChatMessage
    messages: list[SideChatMessage]
