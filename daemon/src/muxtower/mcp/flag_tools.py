"""The concierge's tool for the owner's marks on a session (read, pinned, hidden): listed to the concierge
alone, as the Inbox's are (`McpTools.listed`), so no other session's tool list grows. The same marks the app
sets (`POST /v1/sessions/{id}/read`, `/pin`, `/hide`)."""

from collections.abc import Callable

from pydantic import BaseModel, Field

from muxtower.errors import Invalid
from muxtower.mcp.tool import Tool
from muxtower.sessions.directory import SessionDirectory


class FlagArgs(BaseModel):
    session_id: str = Field(description="from list_sessions")
    read: bool | None = None
    pinned: bool | None = None
    hidden: bool | None = None


class FlagTools:
    def __init__(self, directory: SessionDirectory, changed: Callable[[], None] = lambda: None) -> None:
        self.directory = directory
        self.changed = changed  # the lists show it at once (the app publishes "sessions")

    def tools(self) -> list[Tool]:
        return [
            Tool("set_session_flags", "Set the owner's marks on a session, as in the app: read (false: unread, "
                 "to come back to), pinned, hidden. Only those given change.", FlagArgs, self.set_flags),
        ]  # fmt: skip

    def set_flags(self, args: FlagArgs) -> str:
        if args.read is None and args.pinned is None and args.hidden is None:
            raise Invalid("give read, pinned or hidden")
        s = self.directory.get(args.session_id)
        if args.read is not None:
            self.directory.mark_read(s.id, args.read)
        if args.pinned is not None:
            self.directory.pin(s.id, args.pinned)
        if args.hidden is not None:
            self.directory.hide(s.id, args.hidden)
        self.changed()
        now = self.directory.get(s.id)
        marks = [m for m, on in (("unread", now.unread), ("pinned", now.pinned), ("hidden", now.hidden)) if on]
        return f"{now.name}: {', '.join(marks) or 'read, not pinned, not hidden'}."
