"""An ordinary session can leave one open Todo in its own project. Only the hub resolves that project."""

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from muxtower.errors import Invalid, NotSent, Unavailable
from muxtower.inbox.models import TEXT_CHARS, NewInboxItem
from muxtower.inbox.service import InboxService
from muxtower.mcp.caller import CALLER
from muxtower.mcp.team_tools import Forward
from muxtower.mcp.tool import Tool


class TodoArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=TEXT_CHARS)


def todo_tool(inbox: InboxService, forward: Forward) -> Tool:
    def add(args: TodoArgs) -> str:
        sid = CALLER.get().session_id
        if not sid or sid == inbox.directory.concierge_id:
            raise Invalid("add_todo requires an ordinary session")
        if not args.text.strip():
            raise Invalid("a Todo needs some text")
        try:
            answer = forward("add_todo", args.model_dump(), sid)
        except Invalid as exc:
            if "no team tool" in str(exc):
                raise Unavailable("update the hub to use add_todo") from exc
            raise
        except NotSent as exc:
            raise Unavailable("the hub is unreachable. No Todo was sent.") from exc
        except Unavailable as exc:
            raise Unavailable("the hub did not answer. Check Todo before retrying.") from exc
        if answer is not None:
            return answer

        me = inbox.teams.find(sid)
        if me.session.archived_at or me.session.interrupted_at or me.session.id != sid:
            raise Invalid("add_todo requires an active session")
        if me.project.strip() in ("", "?"):
            raise Invalid("add_todo requires a project")
        try:
            new = NewInboxItem(text=args.text, project=me.project)
        except ValidationError as exc:
            raise Invalid(exc.errors()[0]["msg"]) from exc
        item = inbox.add(new, f"session {sid}")
        return f"Added Todo #{item.id} in {item.project}."

    return Tool(
        "add_todo", "Only when the owner asks, add an open Todo in your project.", TodoArgs, add, sessions_only=True
    )
