"""Who is calling a tool: a device (its token's name), or one of the sessions muxtower started, which reach
it with their own token (`session.<id>.<hook token>`, written into their MCP config when they start)."""

from contextvars import ContextVar
from dataclasses import dataclass

from muxtower.hooks.ports import SESSION_TOKEN_PREFIX


@dataclass(frozen=True)
class Caller:
    actor: str  # as the audit log names it
    session_id: str | None = None  # the session calling, when it reached muxtower as itself
    # A device's token was shown: the owner's. False for a call made outside any request, and for one a node
    # forwards without saying its caller was a device there (`nodes/asked.py`).
    device: bool = True

    @property
    def is_owner(self) -> bool:
        """A device (its token: the app, the CLI, the glasses; or a device on a node, as the node says): the
        owner's own call. A session (an agent, the concierge, a node's session) is not, nor an unknown caller."""
        return self.session_id is None and self.device


UNKNOWN = Caller("unknown", device=False)


CALLER: ContextVar[Caller] = ContextVar("mcp_caller", default=UNKNOWN)


def parse_session_token(presented: str) -> tuple[str, str] | None:
    if not presented.startswith(SESSION_TOKEN_PREFIX):
        return None
    session_id, _, hook_token = presented[len(SESSION_TOKEN_PREFIX) :].partition(".")
    return (session_id, hook_token) if session_id and hook_token else None
