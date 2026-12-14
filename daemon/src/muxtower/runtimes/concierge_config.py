"""A runtime that can host the concierge says how, in its TOML's `[concierge]` table: what confines the agent to
muxtower's MCP tools, and how it is given its model, instructions and name (`concierge/launch.py` builds the
command line). A table that does not confine is no table: the runtime is not offered, logged."""

import logging
from typing import Annotated

from pydantic import BaseModel, Field

from muxtower.runtimes.kinds import ATOMIC, SHIPPED_ONLY

logger = logging.getLogger("muxtower.runtimes")


class ConciergeConfig(BaseModel):
    # What leaves the agent muxtower's MCP tools alone: no shell, no files, no web, no MCP server but muxtower's.
    # Required. Each in its `=` form: an option that takes several values would take what follows a spaced one.
    confine_args: Annotated[list[str], ATOMIC, SHIPPED_ONLY] = Field(default_factory=list)
    # Options the owner's `concierge.args` may not hold (as given, as `name=…`, or by a prefix ending in `*`):
    # args holding one are dropped whole, logged, so nothing added there widens what the concierge may do.
    reserved_args: Annotated[list[str], ATOMIC, SHIPPED_ONLY] = Field(default_factory=list)
    # The model when `concierge.model` is empty. None: the agent's own default (no `model_args` given).
    default_model: str | None = None
    model_args: Annotated[list[str], ATOMIC] = Field(default_factory=list)  # "{model}" in them
    # How it is given its instructions, a file muxtower writes ("{file}" in them). None: they go as its first prompt.
    instructions_args: Annotated[list[str], ATOMIC] = Field(default_factory=list)
    # What also makes it reachable from the agent's own apps, under its name ("{name}" in them): offers the
    # `concierge.remote_control` switch, labelled `reachable_label`. None: no such switch.
    reachable_args: Annotated[list[str], ATOMIC] = Field(default_factory=list)
    reachable_label: str | None = Field(default=None, max_length=60)
    # How its harness keeps it to `allowed_tools` whatever the agent was given (its hooks' `guards`:
    # "pre_tool_use"). Required: one its harness cannot wire, and the table is dropped.
    guard: Annotated[str | None, SHIPPED_ONLY] = None
    # The only tools it may use: names, or prefixes ending in "*". Required, muxtower's among them.
    allowed_tools: Annotated[list[str], ATOMIC, SHIPPED_ONLY] = Field(default_factory=list)
    # The agent's version its confinement was checked on, and how to ask the installed one its version: on
    # another, a warning and one owner Inbox item per version (`concierge/verified.py`); nothing is blocked.
    verified: str | None = Field(default=None, max_length=40)
    version_args: Annotated[list[str], ATOMIC] = Field(default_factory=list)


def _holds(args: list[str], placeholder: str, what: str, file: str) -> list[str]:
    if args and not any(placeholder in arg for arg in args):
        logger.error("ignoring concierge %s in runtime file %s: none of them holds %s", what, file, placeholder)
        return []
    return args


MUXTOWER_TOOLS = "mcp__muxtower__*"
# What a runtime of the owner's own (no shipped counterpart) may let the concierge use: muxtower's tools, and loading
# a schema it already has. Anything wider (Bash, a file tool, another server's) and its table is dropped.
OWN_HOST_TOOLS = frozenset({MUXTOWER_TOOLS, "ToolSearch"})


def within_own_host_tools(allowed: list[str]) -> bool:
    """Whether `allowed` gives no more than OWN_HOST_TOOLS: each one of them, or one of muxtower's tools by name."""
    prefix = MUXTOWER_TOOLS[:-1]
    return all(a in OWN_HOST_TOOLS or (a.startswith(prefix) and "*" not in a) for a in allowed)


def checked_concierge(
    table: ConciergeConfig | None, file: str, guards: frozenset[str] = frozenset()
) -> ConciergeConfig | None:
    """`table` as the concierge can use it; None (logged) when it confines nothing, or names no guard its
    harness can wire (`guards`, its hooks'), or allows no muxtower tool. Arguments missing their placeholder are
    left out, logged: no model given, instructions as the first prompt, no reachable switch."""
    if table is None:
        return None
    if not table.confine_args:
        logger.error("ignoring [concierge] in runtime file %s: it has no confine_args", file)
        return None
    if table.guard is None or table.guard not in guards:
        logger.error("ignoring [concierge] in runtime file %s: its hooks cannot wire guard %r", file, table.guard)
        return None
    if MUXTOWER_TOOLS not in table.allowed_tools:
        logger.error("ignoring [concierge] in runtime file %s: allowed_tools must hold %s", file, MUXTOWER_TOOLS)
        return None
    checked = table.model_copy(
        update={
            "model_args": _holds(table.model_args, "{model}", "model_args", file),
            "instructions_args": _holds(table.instructions_args, "{file}", "instructions_args", file),
            "reachable_args": _holds(table.reachable_args, "{name}", "reachable_args", file),
        }
    )
    return table if checked == table else checked
