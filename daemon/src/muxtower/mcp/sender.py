"""Who a message `send_message` types into a session is from, said at its head, so the receiver can tell
a teammate's words from the owner's own (who types in the app or the terminal, never headed). The head is
added here, from the caller's identity: what the text says of its sender is not believed.

Left without a head, as the receiver must get it exactly (and still audited, with the sender): a slash
command on one line (`/compact`, `slash/syntax.py`: a head would make it prose; one of several lines is headed,
so its command is prose and never run, as whether an agent reads its later lines as a prompt of their own is its
own, and they would reach it as the owner's words), and an answer to what the session asks
right now (it waits on a prompt, or the text is exactly one of the replies its next step offers); still without a
head the text brings."""

from collections.abc import Iterable

from muxtower.errors import Invalid
from muxtower.mcp.caller import Caller
from muxtower.sessions.directory import SessionDirectory
from muxtower.slash.syntax import command_word
from muxtower.teams.heads import MESSAGE, device_label, head_label, session_label, strip_brought
from muxtower.teams.service import TeamService

HEAD = MESSAGE


def sender_label(name: str | None, role: str | None, session_id: str | None, device: str) -> str:
    if session_id is None:
        return device_label(device)
    return session_label(name, role, session_id)


def caller_label(caller: Caller, directory: SessionDirectory, teams: TeamService | None) -> str:
    """Who an MCP caller is, as a head says it: its session's name and role, or the device it wrote with."""
    name = role = None
    if caller.session_id:
        found = directory.find(caller.session_id)
        kept = teams.kept(caller.session_id) if teams else None
        name = found.name if found else None
        role = kept.role if kept and kept.role else ("concierge" if found and found.role else None)
    return sender_label(name, role, caller.session_id, caller.actor)


def without_brought(text: str) -> str:
    """The text without the heads it brings (a head it brings would say it is someone else's); nothing left
    of a text that had something is refused, as an empty Enter would pick what a prompt offers first."""
    body = strip_brought(text)
    if text.strip() and not body.strip():
        raise Invalid("nothing to send once the heads it brings are taken off")
    return body


def head(text: str, label: str) -> str:
    """A text headed with who sent it (`send_message`'s head), the heads it brought taken off."""
    return f"{HEAD} {head_label(label)}]\n{without_brought(text)}"


def one_line_command(text: str) -> bool:
    """A slash command (`slash/syntax.py`) on one line."""
    body = text.strip()
    return command_word(text) is not None and "\n" not in body and "\r" not in body


def headed(text: str, label: str, waiting: bool, replies: Iterable[str]) -> str:
    """The text as typed into the session: headed with who sent it, unless it must arrive as it is."""
    if one_line_command(text) or waiting or text.strip() in {r.strip() for r in replies}:
        return without_brought(text)  # unheaded too: without a head it brings
    return head(text, label)
