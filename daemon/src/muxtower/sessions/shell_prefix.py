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
