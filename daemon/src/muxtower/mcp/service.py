"""The tools muxtower offers over MCP: what an agent (the concierge, or any MCP client with a device
token) needs to look after the owner's other sessions. Output is plain text, short enough to relay."""

from collections.abc import Callable
from dataclasses import replace

from pydantic import BaseModel, Field

from muxtower import __version__
from muxtower.concierge.service import ConciergeService
from muxtower.errors import Conflict, Invalid
from muxtower.mcp.caller import CALLER, Caller
from muxtower.mcp.describe import NOT_THE_CONCIERGE, line
from muxtower.mcp.reach import events_everywhere, listing_everywhere, reaching, starting_anywhere
from muxtower.mcp.sender import HEAD, caller_label, headed
from muxtower.mcp.session_tools import SessionTools
from muxtower.mcp.team_tools import Forward, TeamTools
from muxtower.mcp.tool import Tool
from muxtower.mcp.watch_tools import WatchTools, watch_tools
from muxtower.nodes.protocol import REACH_TOOLS
from muxtower.runtimes.models import AgentState
from muxtower.sessions.archiving import Archiver
from muxtower.sessions.directory import SessionDirectory
from muxtower.sessions.fork import ForkService
from muxtower.sessions.launcher import Launcher
from muxtower.sessions.models import ConversationItemKind, ItemStatus, Listing, Session
from muxtower.sessions.watches import SessionWatches
from muxtower.shared.tool import ShareTool
from muxtower.teams.service import NOTE_CHARS, TeamService
from muxtower.teams.tasks import TaskService
from muxtower.terminal.models import SendInput

REPLY_CHARS = 20000  # a reply is relayed whole, within reason
ITEM_CHARS = 1000
SCREEN_LINES = 60
ALL_ITEMS = 10000


class NoArgs(BaseModel):
    pass


class ListArgs(BaseModel):
    all: bool = Field(default=False, description="also archived and hidden sessions")


class SessionArg(BaseModel):
    session_id: str = Field(description="from list_sessions")


class ReadArgs(SessionArg):
    items: int = Field(default=20, ge=1, le=100, description="how many recent conversation items")
    after: int | None = Field(
        default=None, ge=0, description="only the conversation items after this one (as a [muxtower event] names)"
    )


class EventsArgs(BaseModel):
    after: int = Field(default=0, ge=0, description="the last event number you saw; 0 for all that are kept")


class MessageArgs(SessionArg):
    text: str = Field(
        min_length=1, max_length=20000,
        description="headed with who sent it, unless it answers its prompt or is a slash command",
    )  # fmt: skip


class ApproveArgs(SessionArg):
    option: str | None = Field(default=None, description="option key from read_session; default: the usual yes")
    answers: list[list[str]] | None = Field(
        default=None, description="for a QUESTIONS prompt: the option labels picked for each question, in order"
    )
    expected: str | None = Field(default=None, description="REQUEST id from read_session")


class VersionsArgs(BaseModel):
    pass


class DenyArgs(SessionArg):
    expected: str | None = Field(default=None, description="REQUEST id from read_session")


def _clip(text: str, chars: int) -> str:
    return text if len(text) <= chars else f"{text[:chars]}… ({len(text) - chars} more characters)"


LOOKS_LIKE_AN_ANSWER = 80  # characters: a longer text to a session on a prompt is likely no answer to it


class McpTools:
    def __init__(
        self, directory: SessionDirectory, launcher: Launcher, concierge: ConciergeService | None, hub: str,
        machines: Callable[[], list[str]] = list, teams: TeamService | None = None,
        team_tasks: TaskService | None = None, archiver: Archiver | None = None, forward: Forward | None = None,
        watches: SessionWatches | None = None, forker: ForkService | None = None,
    ) -> None:  # fmt: skip
        self.directory = directory
        self.concierge = concierge
        self.hub = hub
        self.teams = teams
        tools = [
            Tool("list_sessions", "Every agent session the owner has, one per line: id · name · @device it runs "
                 "on (or unknown device) · agent harness · what reaches it (muxtower on a device, through tmux or "
                 "headless, or only the Claude account's Remote Control) · folder · state · one-line summary.",
                 ListArgs, self.list_sessions),
            Tool("read_session", "A session's pending prompt (with option keys), the next step it offers (replies "
                 "to pick, sent with send_message), latest reply and recent conversation (or its terminal screen).",
                 ReadArgs, self.read_session),
            Tool("send_message", "Type into a session at once: only to answer its prompt, send a slash "
                 "command, or pass on the owner's words (say so). It can cut in or be taken as its answer; "
                 "otherwise use send_task.", MessageArgs, self.send_message),
            Tool("approve", "Answer a session's pending permission prompt or question with an option.",
                 ApproveArgs, self.approve),
            Tool("deny", "Decline a session's pending prompt.", DenyArgs, self.deny),
            Tool("interrupt", "Stop what a session is doing (its turn); nothing if it is idle.", SessionArg,
                 self.interrupt),  # fmt: skip
            Tool("versions", "muxtower's version on each machine (hub, nodes).", VersionsArgs, self.versions),
        ]  # fmt: skip
        self.session_tools = SessionTools(directory, launcher, hub, machines, teams, archiver, forker=forker)
        tools += self.session_tools.tools()
        tools += watch_tools(WatchTools(concierge, watches), SessionArg, EventsArgs)
        self.share = ShareTool(lambda session_id, path, caption: self.directory.share(session_id, path, caption))
        tools.append(self.share.tool())
        if teams is not None:
            self.team_tools = TeamTools(teams, team_tasks, forward)
            tools += self.team_tools.tools()
        # A session another machine runs is reached through the hub (`reach.py`).
        tools = [replace(t, run=reaching(t.name, t.run, forward)) if t.name in REACH_TOOLS else t for t in tools]
        # Every machine's sessions, on a node too: its hub lists them, and starts one on another machine.
        everywhere = {
            "list_sessions": lambda t: listing_everywhere(t.name, t.run, forward),
            "start_session": lambda t: starting_anywhere(t.run, forward, hub),
            "list_events": lambda t: events_everywhere(t.run, forward),
            "versions": lambda t: listing_everywhere(t.name, t.run, forward, "version"),
        }
        tools = [replace(t, run=everywhere[t.name](t)) if t.name in everywhere else t for t in tools]
        self.tools = {t.name: t for t in tools}
        # Tools for the concierge alone (the Inbox): no other caller lists or calls them. Set by the app.
        self.concierge_tools: dict[str, Tool] = {}
        self.is_node: Callable[[], bool] = lambda: False
        # This daemon's version and its nodes' (set by the app; a node's is asked of its hub: `versions`).
        self.versions_here: Callable[[], str] = lambda: f"{hub} (this machine) {__version__}"

    def versions(self, _: VersionsArgs) -> str:
        """For an agent that checks what runs where (a PM before a release): no token but its session's."""
        return self.versions_here()

    def is_concierge(self, caller: Caller) -> bool:
        """The concierge, on the hub: a node's sessions never get its tools."""
        concierge = self.concierge.session_id if self.concierge else None
        return concierge is not None and caller.session_id == concierge and not self.is_node()

    def _starting(self, caller: Caller) -> bool:
        pending = self.concierge.starts.pending.session_id if self.concierge else None
        return pending is not None and pending == caller.session_id

    def listed(self, caller: Caller) -> list[Tool]:
        """Clients can cache discovery while tmux still checks startup. Read pending first so a promotion
        between reads cannot return an ordinary session's list. Only find() authorizes a call."""
        concierge = (self._starting(caller) and not self.is_node()) or self.is_concierge(caller)
        ordinary = caller.session_id is not None and not concierge
        tools = [t for t in self.tools.values() if ordinary or not t.sessions_only]
        if concierge:
            tools.extend(self.concierge_tools.values())
        return tools

    def find(self, name: str, caller: Caller) -> Tool | None:
        if self._starting(caller):
            return None
        if tool := self.tools.get(name):
            if tool.sessions_only and (not caller.session_id or self.is_concierge(caller)):
                return None
            return tool
        return self.concierge_tools.get(name) if self.is_concierge(caller) else None

    def _target(self, session_id: str) -> Session:
        session = self.directory.get(session_id)
        if self.concierge and session.id == self.concierge.session_id:
            if CALLER.get().session_id == session.id:
                raise Invalid("that is you, the concierge")
            raise Invalid(NOT_THE_CONCIERGE)
        return session

    def list_sessions(self, args: ListArgs) -> str:
        # The concierge is listed (marked, `describe.named`) for the others to find, but not to itself.
        concierge = self.concierge.session_id if self.concierge else None
        hide = concierge if concierge and CALLER.get().session_id == concierge else None
        sessions = [s for s in self.directory.list() if s.id != hide and (args.all or s.listing is Listing.LISTED)]
        sessions.sort(key=lambda s: (not s.needs_attention, -s.updated_at.timestamp()))
        return "\n".join(line(s, self.hub) for s in sessions) or "No sessions."

    def read_session(self, args: ReadArgs) -> str:
        s = self._target(args.session_id)
        out = [line(s, self.hub, note_chars=NOTE_CHARS)]
        if s.needs_attention and s.pending:
            options = ", ".join(f"{o.key}={o.label}" for o in s.pending.options) or "-"
            out.append(f"PENDING {s.pending.tool_name or s.state.value}: {s.pending.detail or ''} | options: {options}")
            if s.pending.request_id:  # approve/deny with expected= answer only this one
                out.append(f"REQUEST {s.pending.request_id}")
            for n, q in enumerate(s.pending.questions, 1):
                kind = "pick any" if q.multi_select else "pick one"
                out.append(f"QUESTION {n} ({kind}): {q.question} | {', '.join(o.label for o in q.options)}")
            if len(s.pending.questions) > 1 or any(q.multi_select for q in s.pending.questions):
                out.append("Answer every question at once: approve with answers=[[labels of 1], [labels of 2], …]")
        if s.summary and (s.summary.needs or s.summary.recent):
            out.append(f"Turn summary: {s.summary.needs or ''} {s.summary.recent or ''}".strip())
        said = False  # a conversation with something in it (one offered from launch may have nothing yet)
        if s.capabilities.conversation:
            if args.after == 0:  # from the start: the conversation API answers after=0 with the latest items
                page = self.directory.conversation(s.id, 0, ALL_ITEMS)
                page.items = page.items[: args.items]
            else:
                page = self.directory.conversation(s.id, args.after or 0, args.items)
            items = page.items
            said = page.latest_seq > 0 or bool(items)
        if said:
            step = next((i for i in reversed(items) if i.kind == ConversationItemKind.NEXT_STEP), None)
            if step and step.status == ItemStatus.PENDING and step.actions:
                replies = "; ".join(f"{a.label} = send_message {a.message!r}" for a in step.actions)
                out.append(f"NEXT STEP it offers: {step.ask or ''} | replies: {replies}")
            if args.after is None:
                out.append("Recent conversation:")
            else:
                out.append(
                    f"Conversation after item {args.after}:" if items else f"Nothing new after item {args.after}."
                )
            out += [f"#{i.seq} [{i.kind.value}{'/' + i.status.value if i.status else ''}] "
                    f"{(i.tool_name + ' ') if i.tool_name else ''}{_clip(i.text or '', ITEM_CHARS)}"
                    for i in items]  # fmt: skip
            if args.after is not None and items and page.latest_seq > items[-1].seq:
                out.append(f'More: read_session(session_id="{s.id}", after={items[-1].seq})')
        elif s.capabilities.screen:  # none yet (a fresh OpenCode pane: its start screen, an error there) or none
            lines = self.directory.screen(s.id, 0).text.rstrip().splitlines()
            out.append("Screen (no conversation items to page through):" if args.after is not None else "Screen:")
            out += lines[-SCREEN_LINES:]
        elif s.capabilities.conversation:
            out.append("No conversation yet.")
        if s.last_message:
            out.append(f"Latest reply: {_clip(s.last_message, REPLY_CHARS)}")
        caller = CALLER.get().session_id
        marks = getattr(self.directory, "marks", None)
        if (
            caller is not None
            and s.archived_at is None
            and s.state is AgentState.IDLE
            and not s.needs_attention
            and marks is not None
            and marks.get(s.id).started_by == caller
        ):
            out.append(
                f"Note: you started this session ({s.id}) and it is idle — "
                f'call archive_session(session_id="{s.id}") once its task is done.'
            )
        return "\n".join(out)

    def _not_a_trust_prompt(self, s: Session) -> None:
        if self.directory.shows_trust_prompt(s.id):
            raise Conflict(f"{s.name} shows a trust prompt: a trust prompt is the owner's to answer")

    def send_message(self, args: MessageArgs) -> str:
        s = self._target(args.session_id)
        self._not_a_trust_prompt(s)  # typed in, its Enter could trust a folder
        caller = CALLER.get()
        label = caller_label(caller, self.directory, self.teams)
        text = headed(args.text, label, s.needs_attention, self._offered(s))
        if not caller.is_owner:  # an agent's "!cmd" would run as a shell command there (`sessions/shell_prefix.py`)
            self.directory.refuse_unowned_text(s, text)
        mark = self.directory.typed_mark()
        body = SendInput(text=text, enter=True)
        if not s.sleeping:
            self.directory.send_input(s.id, body, push=not caller.is_owner)
        elif not self.directory.send_if_no_dialog(s.id, body):  # woken for it: it may come up on a prompt
            raise Conflict(
                f"{s.name} was asleep and woke up on a prompt: not sent. send_task waits until it is answered"
            )
        if self.directory.sent_after(s.id, mark) is False:
            raise Conflict(
                f"Typed into {s.name}'s input box, but its Enter was not taken: the message waits there unsent "
                "(the owner can send it, and muxtower presses Enter on it again before the next message an agent sends "
                "it). Not delivered yet: do not send it again."
            )
        said = f"Typed into {s.name} directly" + (
            "." if text.startswith(HEAD) else ", as it is (it answers what it asks, or is a command)."
        )
        if s.needs_attention and ("\n" in args.text.strip() or len(args.text) > LOOKS_LIKE_AN_ANSWER):
            said += (
                f" Note: {s.name} is stopped on a prompt, and this may be taken as its answer: for reports and "
                "work, send_task is safer (it waits until the prompt is answered)."
            )
        return said

    def _offered(self, s: Session) -> list[str]:
        """The replies its next step offers now (`read_session` lists them), if it has one."""
        if not s.capabilities.conversation:
            return []
        items = self.directory.conversation(s.id, 0, 20).items
        step = next((i for i in reversed(items) if i.kind == ConversationItemKind.NEXT_STEP), None)
        return [a.message for a in step.actions] if step and step.status == ItemStatus.PENDING else []

    def approve(self, args: ApproveArgs) -> str:
        s = self._target(args.session_id)
        self._not_a_trust_prompt(s)
        result = self.directory.approve(s.id, args.option, args.answers, args.expected)
        return f"{s.name}: answered {result.option or 'the default'}."

    def deny(self, args: DenyArgs) -> str:
        s = self._target(args.session_id)
        self.directory.deny(s.id, args.expected)
        return f"{s.name}: declined."

    def interrupt(self, args: SessionArg) -> str:
        s = self._target(args.session_id)
        state = self.directory.interrupt(s.id)
        return f"{s.name}: nothing was running ({state})." if state == AgentState.IDLE else f"{s.name}: interrupted."
