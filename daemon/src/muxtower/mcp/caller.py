"""Who is calling a tool: a device (its token's name), or one of the sessions muxtower started, which reach
it with their own token (`session.<id>.<hook token>`, written into their MCP config when they start)."""

from contextvars import ContextVar
from dataclasses import dataclass

from muxtower.hooks.ports import SESSION_TOKEN_PREFIX


@dataclass(frozen=True)
class Caller:
    actor: str  # as the audit log names it
    session_id: str | None = None  # the session calling, when it reached muxtower as itself
    # A device's token was shown: the owner's. Said where one is (`mcp/routes.py`, a node that says so:
    # `nodes/asked.py`); anything else, a caller built without it included, is not the owner.
    device: bool = False
    # The `muxtower` command's token (`auth.ports.CLI_TOKEN_NAME`): any process of the owner's can read it, an
    # agent's too, so it is never the owner's, and has none of a device's exemptions (`is_owner`).
    cli: bool = False

    @property
    def is_owner(self) -> bool:
        """A device (its token: the app, the glasses, a paired script; or a device on a node, as the node says):
        the owner's own call. A session (an agent, the concierge, a node's session) is not, nor the `muxtower`
        command's token (`cli`), nor an unknown caller."""
        return self.session_id is None and self.device and not self.cli


UNKNOWN = Caller("unknown")


CALLER: ContextVar[Caller] = ContextVar("mcp_caller", default=UNKNOWN)


def parse_session_token(presented: str) -> tuple[str, str] | None:
    if not presented.startswith(SESSION_TOKEN_PREFIX):
        return None
    session_id, _, hook_token = presented[len(SESSION_TOKEN_PREFIX) :].partition(".")
    return (session_id, hook_token) if session_id and hook_token else None
