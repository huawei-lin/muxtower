"""Where a Remote Control session's conversation is on the machine it runs on: read there (the hub's own
machine, or a node asked over the link: `claude_conversation`). Claude Code's process file for it names the
conversation (`sessionId`) and its folder; its transcript is `projects/<folder>/<id>.jsonl`, or where that
went on (`continued-in`), which is what is resumed."""

from muxtower.agents.accounts import Accounts
from muxtower.continuing.ports import Place
from muxtower.sessions.interrupted import agent_id_of
from muxtower.sessions.ports import ClaudeProcessPort, ConversationLookup


def look(
    processes: ClaudeProcessPort, remote_id: str | None, agent_id: str | None, accounts: Accounts | None = None
) -> Place:
    """Blocking (files). By its Remote Control id while a process file names it, else by the conversation's
    own id (once known: a Retry after the Claude app let go of it)."""
    lookup = processes if isinstance(processes, ConversationLookup) else None
    found = lookup.conversation_of(remote_id) if remote_id and lookup else None
    agent = agent_id or (found[0] if found else None)
    if agent is None:
        return Place(None, None, False, False)
    transcript = lookup.transcript_for(agent) if lookup else None
    # Where it went on, if it did (a move to the background): that is the conversation now.
    resumed = agent_id_of(transcript) or agent
    holders = [h for a in dict.fromkeys((agent, resumed)) if lookup and (h := lookup.holder(a)) is not None]
    holder = holders[0] if holders else None
    return Place(
        resumed,
        (found[1] if found else None) or None,
        transcript is not None,
        holder is not None,
        holder,
        accounts.claude_email() if accounts else None,
        accounts.claude_login_label() if accounts else None,
    )
