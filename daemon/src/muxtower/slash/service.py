"""What is kept of a message the owner sends: only a slash command (`/` and one word, as the app's
`isSlashCommand` and `claude_conversation.SLASH`), its word and an argument of at most `MAX_ARGUMENT` characters
on one line; a longer argument is not kept, the command alone is. An argument is the owner's own words (a path, a
note, once even a secret), so it is offered only once the same full text was sent twice: until then only its
digest is kept, and what a command offers stays as it was. Counted per runtime, as each agent has its own
commands; what is suggested is learned from use alone."""

import hashlib
import re
from collections.abc import Callable
from datetime import UTC, datetime

from muxtower.slash.models import MAX_ARGUMENT, MAX_COMMAND, MIN_USES, SlashCommands
from muxtower.slash.store import SlashCommandStore

# `/word`, then nothing or whitespace and the rest: linear on any text.
COMMAND = re.compile(r"/([^\s/]+)(?:\s+(.*))?", re.DOTALL)


def parse(text: str) -> tuple[str, str] | None:
    """(command word, the text to keep) of a message that is a slash command; None for any other message."""
    found = COMMAND.fullmatch(text.strip())
    if found is None or len(found[1]) > MAX_COMMAND:
        return None
    command, argument = found[1], (found[2] or "").strip()
    if not argument or len(argument) > MAX_ARGUMENT or "\n" in argument or "\r" in argument:
        return command, f"/{command}"
    return command, f"/{command} {argument}"


class SlashMemory:
    def __init__(self, store: SlashCommandStore, clock: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
        self.store = store
        self.clock = clock

    def sent(self, runtime: str, text: str) -> bool:
        """The owner sent `text` to a session of `runtime`: counted when it is a slash command. Whether it was."""
        found = parse(text)
        if found is None or not runtime:
            return False
        command, full = found
        digest = hashlib.sha256(full.encode()).hexdigest() if full != f"/{command}" else None
        self.store.used(runtime, command, full, digest, self.clock())
        return True

    def suggested(self, runtime: str) -> SlashCommands:
        return SlashCommands(commands=self.store.ranked(runtime, MIN_USES))

    def forget(self, runtime: str, command: str) -> bool:
        return self.store.forget(runtime, command)
