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

A slash command is checked by the start of the text alone (`slash/syntax.py`, the one rule for what is a slash
command): an agent takes a message for one only when it starts with "/" and a word, after any whitespace, so a line
further down that starts with "/" (a `/**` line in a pasted diff, a path) is prose. One the receiving session's
runtime does not list in `agent_slash_commands` is refused (`slash_command`). Every message of more than one line
goes in as one paste (`terminal/service.py`, bracketed where the agent asks for it, as an agent must for the owner's
messages of several lines to arrive as one), or over its agent's own link whole, so its later lines start no prompt.
Only a control character can: an Escape can end the paste early (then each line break is an Enter), and typed, a
lone carriage return sends what came before it and a Ctrl-U empties the box. So a text that holds one (but a tab, or
the carriage return of a CRLF line break) is checked at every line and after every such character, as the shell
prefix is. A skill or custom command can run shell commands as it loads (`!`-blocks), and others change the agent's
settings, permissions or sign-in; an agent may send only the few that change nothing outside the conversation
(`/compact`, `/clear`…). The owner's runtime file may add some.

The owner's own input (a device: the app, the terminal, voice, the glasses, a quick reply) is never checked."""

import re
import unicodedata
from collections.abc import Iterable

from muxtower.errors import Conflict
from muxtower.runtimes.spec import Runtime
from muxtower.sessions.models import Session
from muxtower.slash.syntax import command_word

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


# A control character that can start a prompt past the text's start (see above): any C0 or C1 one but a tab and a
# line feed. Checked after CRLF line breaks are read as line feeds.
PROMPT_BREAKS = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")


def slash_command(text: str, allowed: Iterable[str]) -> str | None:
    """The slash command `text` starts with (`slash/syntax.py`: after its whitespace, line breaks too; in NFKC form,
    a full-width "／" too) that `allowed` does not list (case ignored); None when it is allowed, or the text is no
    command. A text holding a control character that can start a prompt of its own is checked at the start of
    every line and after every such character."""
    allow = {a.lower() for a in allowed}
    pieces = BREAKS.split(text) if PROMPT_BREAKS.search(text.replace("\r\n", "\n")) else [text]
    for piece in pieces:
        word = command_word(piece)
        if word is not None and word.lower() not in allow:
            return word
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
    """Raises Conflict (said to the sender) when `text` starts with a slash command agents may not send."""
    if (command := slash_command(text, allowed)) is None:
        return
    listed = ", ".join(f"/{a}" for a in sorted(allowed)) or "none"
    raise Conflict(
        f"muxtower refuses the slash command /{command} into {where} from anyone but the owner (text that starts "
        f"with /{command} reads as a command): agents may send only {listed} there (its runtime's "
        f"agent_slash_commands). Reword it so that it does not start with /{command}, or ask the owner."
    )
