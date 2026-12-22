"""Text muxtower types into a session for anyone but the owner never runs as a shell command there.

An agent's prompt runs input that starts with one of its runtime's `shell_prefixes` ("!" in Claude Code, Codex and
OpenCode) as a shell command: typed, or pasted into an empty prompt; as the user, outside its tools, so no tool
list, PreToolUse hook or permission rule sees it. Text an agent sends (send_message, send_task, start_session), a
trigger's, the Inbox's hand-off and muxtower's own relays is refused when any line of it would start with one, after
its whitespace and format characters (Unicode Cf: a byte-order mark, a zero-width space): refused whole, never
changed, and the sender told why. Any line, not just the first: a message goes in as one paste today, but a paste
the agent does not take as one (no bracketed paste) sends each line as its own prompt. A control character (Ctrl-U,
Escape, a carriage return) counts as a line break: typed into a terminal, one can empty the box or send what came
before it, and what follows then starts a prompt of its own. Each line's start is compared in its NFKC form: a
full-width "！" (a CJK input method's) or a small "﹗" reads as "!". No agent's docs say it takes those for its
prefix; refusing them costs a line that starts with one, which CJK text seldom does.

A slash command is checked by the start of the text (`slash/syntax.py`, the one rule for what is a slash command)
where the receiving runtime's prompt takes a message of several lines as one prompt (`paste_is_one_prompt`): an agent
then takes a message for one only when it starts with "/" and a word, after any whitespace, so a line further down
that starts with "/" (a `/**` line in a pasted diff, a path) is prose. Every message of more than one line goes in
as one paste (`terminal/service.py`, `paste-buffer -p`): bracketed, as such a runtime asks for, its line breaks are
no Enter. Where the runtime does not say so (a runtime file's REPL or wrapper, a runtime not known here), each line's
start is checked, as each line may arrive as a prompt of its own. A session linked to its agent's own server (Codex's
app-server thread, OpenCode's server) or reached over Remote Control gets the text whole over that link, and those
servers are not known to parse a slash command from a message's body (assumed, from their APIs taking a message as
the user's words). Even then a control character can start a prompt past the start: an Escape can end the paste
early (then each line break is an Enter), and typed, a lone carriage return sends what came before it and a Ctrl-U
empties the box. So a text that holds one (but a tab, or the carriage return of a CRLF line break) is checked at
every line and after every such character, as the shell prefix always is. One the receiving session's runtime does
not list in `agent_slash_commands` is refused (`slash_command`). A skill or custom command can run shell commands as
it loads (`!`-blocks), and others change the agent's settings, permissions or sign-in; an agent may send only the
few that change nothing outside the conversation (`/compact`, `/clear`…). The owner's runtime file may add some.

Text goes into a pane without its paste markers and control characters (`terminal/as_sent.py`), and whole over an
agent's own server or on its command line: both forms are checked, as taking a marker out can put a "!" or a "/" at a
line's start.

The owner's own input (a device: the app, the terminal, voice, the glasses, a quick reply) is never checked."""

import re
import unicodedata
from collections.abc import Iterable
from typing import NamedTuple

from muxtower.errors import Conflict
from muxtower.runtimes.spec import Runtime
from muxtower.sessions.models import Session
from muxtower.slash.syntax import command_word, lead_off
from muxtower.terminal.as_sent import as_sent

# A line break, or any C0/C1 control character but a tab: each can start a new prompt (see above). Linear.
BREAKS = re.compile(r"[\x00-\x08\x0a-\x1f\x7f-\x9f\u2028\u2029]")


def _forms(text: str) -> list[str]:
    """`text` as given, and as it goes into a pane, when that differs."""
    return list(dict.fromkeys((text, as_sent(text))))


def shell_line(text: str, prefixes: Iterable[str]) -> str | None:
    """The shell prefix some line of `text` starts with (after its whitespace and format characters, as
    `slash/syntax.lead_off` takes them off: a prompt may drop a leading byte-order mark or zero-width space), if one
    does."""
    found = [p for p in prefixes if p]
    if not found:
        return None
    longest = max(len(p) for p in found)
    for part in (part for form in _forms(text) for part in BREAKS.split(form)):
        # A compatibility form of its start as what it stands for (NFKC; blanks it gives are taken off again).
        start = lead_off(unicodedata.normalize("NFKC", lead_off(part)[: longest * 4]))
        for prefix in found:
            if start.startswith(prefix):
                return prefix
    return None


# A control character that can start a prompt past the text's start (see above): any C0 or C1 one but a tab and a
# line feed. Checked after CRLF line breaks are read as line feeds.
PROMPT_BREAKS = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")


def slash_command(text: str, allowed: Iterable[str], one_prompt: bool = False) -> str | None:
    """A slash command (`slash/syntax.py`: after whitespace, line breaks and format characters too; in NFKC form, a
    full-width "／" too) that `allowed` does not list (case ignored), or None. `one_prompt` (its runtime's
    `paste_is_one_prompt`): only the text's start counts, unless it holds a control character that can start a
    prompt of its own; otherwise the start of every line and of what follows every such character."""
    allow = {a.lower() for a in allowed}
    for form in _forms(text):
        whole = one_prompt and not PROMPT_BREAKS.search(form.replace("\r\n", "\n"))
        for piece in [form] if whole else BREAKS.split(form):
            word = command_word(piece)
            if word is not None and word.lower() not in allow:
                return word
    return None


class SlashRule(NamedTuple):
    """How a runtime takes others' slash commands, read together so they cannot drift apart: the commands agents may
    send (`agent_slash_commands`), and whether only a text's start counts (`paste_is_one_prompt`)."""

    allowed: list[str]
    one_prompt: bool


def runtime_slash_rule(runtime: Runtime | None) -> SlashRule:
    """Its runtime's rule; for a runtime not known here (a node's own) no command, every line checked."""
    if runtime is None:
        return SlashRule([], False)
    return SlashRule(list(runtime.config.agent_slash_commands), runtime.config.paste_is_one_prompt)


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


def refuse_slash(text: str, runtime: Runtime | None, where: str) -> None:
    """Raises Conflict (said to the sender) when `text` would start a slash command agents may not send, by its
    runtime as known here (none known: no command allowed, every line checked)."""
    allowed, one_prompt = runtime_slash_rule(runtime)
    if (command := slash_command(text, allowed, one_prompt)) is None:
        return
    listed = ", ".join(f"/{a}" for a in sorted(allowed)) or "none"
    raise Conflict(
        f"muxtower refuses the slash command /{command} into {where} from anyone but the owner (text that starts "
        f"with /{command}, after any whitespace, reads as a command, and so does a line that does in a runtime "
        f"that may take each line as a prompt of its own): agents may send only {listed} there (its runtime's "
        f"agent_slash_commands). Reword it so that it does not start a line with /{command}, or ask the owner."
    )
