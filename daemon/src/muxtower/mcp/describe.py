"""How the MCP tools say what a session is, keeping three things apart: the device it runs on, what
reaches it (the muxtower daemon on a device, through tmux, headless or Codex's shared app-server, or only the
Claude account's Remote Control), and the agent harness (Claude Code from the CLI, the desktop app…, or Codex). What is
not known is said to be unknown: a session nobody places is not the hub's."""

from muxtower.nodes.processes import platform_of
from muxtower.runtimes.errors import OWNERS
from muxtower.runtimes.models import AgentState
from muxtower.sessions.failures import failure_said
from muxtower.sessions.models import Session, SessionRole
from muxtower.sessions.ports import SessionSource

# Where it was started, from `origin` (as the app's facets.ts reads it).
ORIGINS = (
    ("desktop", "desktop app"), ("android", "Android app"), ("ios", "iOS app"), ("mobile", "mobile app"),
    ("vscode", "VS Code"), ("jetbrains", "JetBrains"), ("sdk", "SDK"), ("web", "web"), ("claude_ai", "web"),
    ("cli", "CLI"),
)  # fmt: skip
PLATFORMS = {"darwin": "a Mac", "win32": "a Windows PC"}


def named(s: Session) -> str:
    """Its name, and, for the concierge (as its service records its session, `decorate.py`: never by name or
    role), what it is, so an agent looking for it finds it whatever the owner named it."""
    return f"{s.name} · concierge (the owner's assistant)" if s.role == SessionRole.CONCIERGE else s.name


# Another agent's tool aimed at the concierge (it is the owner's, run by muxtower): what it may do instead.
NOT_THE_CONCIERGE = 'that is the concierge: hand it work with send_task(to="concierge")'


def owner_mark(s: Session) -> str:
    """What waits for the owner, said beside its state: its agent's prompt (it is stopped), or only a trigger its
    agent made, to approve (it works on)."""
    if s.state == AgentState.ERROR:
        error = s.pending.error if s.pending else None
        owner = " · NEEDS THE OWNER" if error is not None and error.kind in OWNERS else ""
        return f"{owner} · TURN FAILED: {failure_said(s)}"
    if s.needs_attention:
        return " · NEEDS THE OWNER"
    return " · NEEDS THE OWNER (a trigger to approve)" if s.needs_you else ""


def device(s: Session) -> str:
    """Its machine as the owner sees it: its label (`nodes/labels.py`), else its name."""
    if s.machine:
        return s.machine_label or s.machine
    kind = PLATFORMS.get(platform_of(s.cwd) or "")
    return f"unknown device ({kind}, by its folder)" if kind else "unknown device"


def label(s: Session) -> str:
    """Its runtime's label (`RuntimeConfig.label`), or its name from a daemon too old to send one."""
    return s.runtime_label or s.runtime


def harness(s: Session) -> str:
    name = label(s)
    if s.capabilities.headless:  # its source says it runs without a terminal
        return f"{name} (headless)"
    origin = (s.origin or "").lower()
    started = next((label for key, label in ORIGINS if key in origin), None)
    return f"{name} ({started})" if started else name


def reached(s: Session, hub: str) -> str:
    daemon = f"muxtower on {s.node or hub}"
    also = ""
    if s.remote_id and s.capabilities.linked_thread:
        also = f", also in {label(s)}'s shared app-server"
    elif s.capabilities.remote_control or (s.capabilities.remote_control is None and s.remote_id):
        also = ", also Remote Control"  # (None: a node before the field, where `remote_id` meant it)
    elif s.remote_id:
        also = f", also on {label(s)}'s server"  # a pane linked to its agent's own server
    if s.source is SessionSource.LAUNCHED:
        return f"{daemon}: started in tmux{also}"
    if s.source is SessionSource.ADOPTED:
        return f"{daemon}: found in tmux{also}"
    if s.capabilities.headless:
        return f"{daemon}: headless"
    if s.source is SessionSource.CODEX_SHARED:
        return f"{daemon}: in {label(s)}'s shared app-server"
    return "the Claude account's Remote Control"


def line(s: Session, hub: str, note_chars: int = 40) -> str:
    """One session in a line; its role's note cut to `note_chars` (read_session, one session: all of it)."""
    said = (s.summary.detail or s.summary.recent or "") if s.summary else ""
    if not said and s.last_message and s.last_message.strip():
        said = s.last_message.strip().splitlines()[0][:160]
    marks = (
        ("archived", s.archived_at),
        ("hidden", s.hidden),
        ("pinned", s.pinned),
        ("unread", s.unread),
        ("offline", s.offline),
    )
    flags = [f for f, on in marks if on]
    state = " ".join([s.state.value, *flags]) + owner_mark(s)
    where = f"in {s.folder}" if s.folder else "folder unknown"
    if s.fork_of:
        where += f" · {'side chat' if s.side_chat else 'fork'} of {s.fork_of}"
    note = f" — {_short(s.team_note, note_chars)}" if s.team_note else ""
    role = f"role: {s.team_role}{note}" if s.team_role else "no role"
    team = f"{role} · project {s.project}" if s.project else role
    via = f"via {reached(s, hub)}"
    return f"{s.id} · {named(s)} · {team} · @{device(s)} · {harness(s)} · {via} · {where} · {state} · {said}"


def _short(text: str, limit: int = 40) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"
