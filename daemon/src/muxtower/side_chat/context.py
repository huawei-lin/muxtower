"""Prompt and context builder for per-session side chat (pure)."""

from collections.abc import Sequence

from muxtower.runtimes.spec import ANSI
from muxtower.sessions.models import ConversationItem, ConversationItemKind
from muxtower.side_chat.models import SideChatMessage, SideChatRole

MAX_CONTEXT_ITEMS = 40
MAX_CONTEXT_CHARS = 12_000
MAX_SCREEN_CHARS = 8_000
MAX_HISTORY_MESSAGES = 20
MAX_HISTORY_CHARS = 12_000

INSTRUCTIONS = (
    "You are answering a side-chat question alongside an active coding-agent session. "
    "Use the session context, selected excerpt, and prior side-chat turns as reference. "
    "Answer concisely and clearly in Markdown, in the same language as the user's question. "
    "You may use read-only file inspection and web search when needed to verify facts or code details, "
    "but never modify files, run state-changing commands, or alter the workspace."
)


def _clip_tail(chunks: list[str], budget: int) -> str:
    kept: list[str] = []
    used = 0
    for chunk in reversed(chunks):
        cost = len(chunk) + (2 if kept else 0)
        if used + cost > budget:
            if not kept and budget > 20:
                kept.append("…" + chunk[-(budget - 1) :])
            break
        kept.append(chunk)
        used += cost
    kept.reverse()
    return "\n\n".join(kept)


def format_session_context(items: Sequence[ConversationItem], screen: str | None = None) -> str:
    """Compact text view of the main session's recent turns (or plain terminal screen fallback)."""
    chunks: list[str] = []
    for item in items[-MAX_CONTEXT_ITEMS:]:
        if item.kind == ConversationItemKind.PROMPT and item.text:
            chunks.append(f"User:\n{item.text.strip()}")
        elif item.kind == ConversationItemKind.REPLY and item.text:
            chunks.append(f"Assistant:\n{item.text.strip()}")
        elif item.kind == ConversationItemKind.TOOL and (item.description or item.tool_name):
            label = item.description or item.tool_name or ""
            chunks.append(f"[Tool] {label.strip()}")
    if chunks:
        return _clip_tail(chunks, MAX_CONTEXT_CHARS)
    if screen:
        plain = ANSI.sub("", screen).strip()
        if len(plain) > MAX_SCREEN_CHARS:
            plain = "…" + plain[-(MAX_SCREEN_CHARS - 1) :]
        return plain
    return ""


def format_history(messages: Sequence[SideChatMessage]) -> str:
    """Recent turns of this session's side chat."""
    chunks: list[str] = []
    for msg in messages[-MAX_HISTORY_MESSAGES:]:
        speaker = "User" if msg.role == SideChatRole.USER else "Assistant"
        if msg.quote:
            quoted = "\n".join(f"> {line}" for line in msg.quote.splitlines())
            chunks.append(f"{speaker}:\n{quoted}\n\n{msg.content}")
        else:
            chunks.append(f"{speaker}:\n{msg.content}")
    return _clip_tail(chunks, MAX_HISTORY_CHARS)


def build_payload(
    *,
    session_name: str,
    context: str,
    history: Sequence[SideChatMessage],
    quote: str | None,
    question: str,
) -> str:
    """Structured prompt payload passed to the runtime CLI."""
    sections = [f"<session_name>\n{session_name}\n</session_name>"]
    if context:
        sections.append(f"<session_context>\n{context}\n</session_context>")
    if history:
        formatted = format_history(history)
        if formatted:
            sections.append(f"<side_chat_history>\n{formatted}\n</side_chat_history>")
    if quote:
        sections.append(f"<selected_excerpt>\n{quote}\n</selected_excerpt>")
    sections.append(f"<question>\n{question}\n</question>")
    return "\n\n".join(sections)
