"""Text muxtower types into a session for anyone but the owner never runs as a shell command there.

An agent's prompt runs input that starts with one of its runtime's `shell_prefixes` ("!" in Claude Code, Codex
and OpenCode) as a shell command: typed, or pasted into an empty prompt; as the user, outside its tools, so no tool
list, PreToolUse hook or permission rule sees it. Text an agent sends (send_message, send_task, start_session), a
trigger's, the Inbox's hand-off and muxtower's own relays is refused when any line of it would start with one, after
its whitespace: refused whole, never changed, and the sender told why. Any line, not just the first: a message
goes in as one paste today, but a paste the agent does not take as one (no bracketed paste) sends each line as its
own prompt. A control character (Ctrl-U, Escape, a carriage return) counts as a line break: typed into a terminal,
one can empty the box or send what came before it, and what follows then starts a prompt of its own. Each line's
start is compared in its NFKC form: a full-width "！" (a CJK input method's) or a small "﹗" reads as "!". No agent's
docs say it takes those for its prefix; refusing them costs a line that starts with one, which CJK text seldom does.

A slash command is checked the same way, at the start of any line: one the receiving session's runtime does not
list in `agent_slash_commands` is refused (`slash_command`). A skill or custom command can run shell commands as it
loads (`!`-blocks), and others change the agent's settings, permissions or sign-in; an agent may send only the few
that change nothing outside the conversation (`/compact`, `/clear`…). The owner's runtime file may add some.

The owner's own input (a device: the app, the terminal, voice, the glasses, a quick reply) is never checked."""

import re
import unicodedata
from collections.abc import Iterable

from muxtower.errors import Conflict
from muxtower.runtimes.spec import Runtime
from muxtower.sessions.models import Session

# A line break, or any C0/C1 control character but a tab: each can start a new prompt (see above). Linear.
BREAKS = re.compile(r"[\x00-\x08\x0a-\x1f\x7f-\x9f\u2028\u2029]")


def shell_line(text: str, prefixes: Iterable[str]) -> str | None:
    """The shell prefix some line of `text` starts with (after its whitespace), if one does."""
    found = [p for p in prefixes if p]
    if not found:
        return None
    longest = max(len(p) for p in found)
    for part in BREAKS.split(text):
        # A compatibility form of its start as what it stands for (NFKC; whitespace it gives is taken off again).
        start = unicodedata.normalize("NFKC", part.lstrip()[: longest * 4]).lstrip()
        for prefix in found:
            if start.startswith(prefix):
                return prefix
    return None


# A slash command at a line's start: `/word`, then whitespace or the end (as `slash/service.py` parses one), so a
# path ("/tmp/x") is none. Linear.
COMMAND_START = re.compile(r"/([^\s/]+)(?:\s|$)")
SLASH_SCAN = 200  # characters of a line's start looked at: a command word is at most 64 (`slash/models.py`)


def slash_command(text: str, allowed: Iterable[str]) -> str | None:
    """A slash command some line of `text` starts with (after its whitespace, in its NFKC form: a full-width "／"
    too) that `allowed` does not list (case ignored); None when every one is allowed, or there is none."""
    allow = {a.lower() for a in allowed}
    for part in BREAKS.split(text):
        start = unicodedata.normalize("NFKC", part.lstrip()[:SLASH_SCAN]).lstrip()
        found = COMMAND_START.match(start)
        if found is not None and found[1].lower() not in allow:
            return found[1]
    return None


def runtime_slash_commands(runtime: Runtime | None) -> list[str]:
    """What an agent may send its sessions; none for a runtime not known here (a node's own: refused, not let in)."""
    return list(runtime.config.agent_slash_commands) if runtime else []


def runtime_prefixes(runtime: Runtime | None) -> list[str]:
    return list(runtime.config.shell_prefixes) if runtime else []


def session_prefixes(session: Session, runtime: Runtime | None) -> list[str]:
    """Its runtime's prefixes as known here, and as its session says (a node's own runtime file may add some).
    `bang_commands` says "!" too, for a session reported by a node from before `shell_prefixes`."""
    caps = session.capabilities
    bang = ["!"] if caps.bang_commands else []
    return sorted({*runtime_prefixes(runtime), *caps.shell_prefixes, *bang})


def refusal(prefix: str, where: str) -> str:
    return (
        f"muxtower refuses text that starts a line with {prefix!r} into {where}: it would run as a shell command "
        f"there. Reword it so that no line starts with {prefix!r}."
    )


def refuse(text: str, prefixes: Iterable[str], where: str) -> None:
    """Raises Conflict (said to the sender) when a line of `text` would start with a shell prefix."""
    if (prefix := shell_line(text, prefixes)) is not None:
        raise Conflict(refusal(prefix, where))


def refuse_slash(text: str, allowed: Iterable[str], where: str) -> None:
    """Raises Conflict (said to the sender) when a line of `text` would start a slash command agents may not send."""
    if (command := slash_command(text, allowed)) is None:
        return
    listed = ", ".join(f"/{a}" for a in sorted(allowed)) or "none"
    raise Conflict(
        f"muxtower refuses the slash command /{command} into {where} from anyone but the owner (a line starting "
        f"with /{command} reads as a command): agents may send "
        f"only {listed} there (its runtime's agent_slash_commands). Reword it so that no line starts with "
        f"/{command}, or ask the owner."
    )
