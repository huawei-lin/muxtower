"""Where a Remote Control session's conversation is on the machine it runs on: read there (the hub's own
machine, or a node asked over the link: `claude_conversation`). Claude Code's process file for it names the
conversation (`sessionId`) and its folder; its transcript is `projects/<folder>/<id>.jsonl`, or where that
went on (`continued-in`), which is what is resumed. Then whether the resume would start there (`Preflight`:
the checks the launch makes, without starting), so nothing is archived on hope."""

from collections.abc import Callable

from muxtower.agents.accounts import Accounts
from muxtower.continuing.ports import Place
from muxtower.sessions.ports import ClaudeProcessPort, ConversationLookup
from muxtower.sessions.transcript_formats import agent_id_of

RUNTIME = "claude-code"  # what a Remote Control session's conversation is resumed with

# (folder, conversation id) → why `claude --resume <id>` in that folder would not start here, else None.
Preflight = Callable[[str, str], str | None]


def look(
    processes: ClaudeProcessPort, remote_id: str | None, agent_id: str | None, accounts: Accounts | None = None,
    cwd: str | None = None, preflight: Preflight | None = None, transcript_key: str | None = None,
) -> Place:  # fmt: skip
    """Blocking (files). By its Remote Control id while a process file names it, else by the conversation's
    own id (once known: a Retry after the Claude app let go of it). `cwd`: the folder it is to start in, when
    known already (else its process file's); with `preflight`, the start is checked there. `transcript_key`: the
    RUNTIME's transcript format, which reads the conversation's id off where it went on."""
    lookup = processes if isinstance(processes, ConversationLookup) else None
    found = lookup.conversation_of(remote_id) if remote_id and lookup else None
    agent = agent_id or (found[0] if found else None)
    if agent is None:
        return Place(None, None, False, False)
    transcript = lookup.transcript_for(agent) if lookup else None
    # Where it went on, if it did (a move to the background): that is the conversation now.
    resumed = agent_id_of(transcript, transcript_key) or agent
    holders = [h for a in dict.fromkeys((agent, resumed)) if lookup and (h := lookup.holder(a)) is not None]
    holder = holders[0] if holders else None
    folder = (found[1] if found else None) or cwd or None
    unready = None
    if preflight is not None:
        unready = preflight(folder, resumed) if folder else "its folder there is not known"
    return Place(
        resumed,
        folder,
        transcript is not None,
        holder is not None,
        holder,
        accounts.email(RUNTIME) if accounts else None,
        accounts.login_label(RUNTIME) if accounts else None,
        preflight is not None,
        unready,
    )
