"""What a node asks of its hub (protocol 2): a team tool one of its sessions called, answered here, where
every session is seen. The caller is the node's session as the hub lists it (`<node>~<id>`), so a node
speaks only for its own sessions."""

import asyncio
import logging
from collections.abc import Callable
from typing import Any

from pydantic import ValidationError

from muxtower.chips.project_colours import ProjectColour, ProjectColourStore
from muxtower.chips.project_order import ProjectOrder, ProjectOrderStore
from muxtower.chips.service import ChipGroups, ChipGroupStore
from muxtower.errors import Invalid
from muxtower.inbox import routes as inbox_routes
from muxtower.inbox.service import InboxService
from muxtower.mcp.caller import CALLER, Caller
from muxtower.mcp.service import McpTools
from muxtower.nodes import protocol
from muxtower.nodes.source import SEPARATOR
from muxtower.playbook import routes as playbook_routes
from muxtower.playbook.service import PlaybookStore
from muxtower.slash import routes as slash_routes
from muxtower.slash.service import SlashMemory
from muxtower.teamtrust import routes as team_trust_routes
from muxtower.teamtrust.marks import TeamMarks

logger = logging.getLogger("muxtower.nodes")


def _team_tool(tools: McpTools, node: str, params: dict[str, Any]) -> str:
    name = str(params.get("tool"))
    tool = tools.tools.get(name)
    if (
        name not in protocol.TEAM_TOOLS | protocol.REACH_TOOLS | protocol.LISTING_TOOLS | protocol.TRIGGER_TOOLS
        or tool is None
    ):
        raise Invalid(f"no team tool {name!r} here")
    try:
        args = tool.args.model_validate(params.get("arguments") or {})
    except ValidationError as exc:
        raise Invalid(f"bad arguments: {exc.errors()[0]['msg']}") from exc
    session = params.get("session_id")
    if tool.sessions_only and (not isinstance(session, str) or not session or params.get("owner")):
        raise Invalid("only a session can call this tool")
    # The owner only when the node says its caller was a device there; a node from before `owner` never is.
    owner = not session and params.get("owner") is True
    CALLER.set(Caller(f"node {node}", f"{node}{SEPARATOR}{session}" if session else None, device=owner))
    return tool.run(args)


def _chip_groups(store: ChipGroupStore | None, params: dict[str, Any]) -> dict[str, Any]:
    if store is None:
        raise Invalid("unknown method chip_groups")
    put = params.get("put")
    groups = store.load() if put is None else store.replace(ChipGroups.model_validate(put))
    return groups.model_dump()


def _project_order(store: ProjectOrderStore | None, params: dict[str, Any]) -> dict[str, Any]:
    if store is None:
        raise Invalid("unknown method project_order")
    put = params.get("put")
    order = store.load() if put is None else store.replace(ProjectOrder.model_validate(put))
    return order.model_dump()


def _project_colours(store: ProjectColourStore | None, params: dict[str, Any]) -> dict[str, Any]:
    if store is None:
        raise Invalid("unknown method project_colours")
    put = params.get("put")
    colours = store.load() if put is None else store.choose(ProjectColour.model_validate(put))
    return colours.model_dump()


def _playbook(store: PlaybookStore | None, node: str, params: dict[str, Any]) -> Any:
    if store is None:
        raise Invalid("unknown method playbook")
    return playbook_routes.answer(store, params, f"a device through {node}")


def _inbox(inbox: InboxService | None, node: str, params: dict[str, Any]) -> Any:
    return inbox_routes.answer(inbox, params, f"a device through {node}")


# The hub's triggers (`triggers/routes.py` answer): what a node asks, and its name.
TriggerAnswer = Callable[[dict[str, Any], str], Any]


def _triggers(triggers: TriggerAnswer | None, node: str, params: dict[str, Any]) -> Any:
    if triggers is None:
        raise Invalid("unknown method triggers")
    return triggers(params, node)


async def answer(
    tools: McpTools, node: str, frame: dict[str, Any], chips: ChipGroupStore | None = None,
    playbook: PlaybookStore | None = None, triggers: TriggerAnswer | None = None,
    order: ProjectOrderStore | None = None, colours: ProjectColourStore | None = None,
    inbox: InboxService | None = None, slash: SlashMemory | None = None,
    team_trust: tuple[TeamMarks, Callable[[str, Any], None]] | None = None,
) -> str:  # fmt: skip
    """The reply frame to a node's request."""
    method, params = frame.get("method"), frame.get("params") or {}
    try:
        if method not in protocol.HUB_METHODS:
            raise Invalid(f"unknown method {method}")
        if method == "playbook":
            return protocol.answer(frame["id"], await asyncio.to_thread(_playbook, playbook, node, params))
        if method == "triggers":
            return protocol.answer(frame["id"], await asyncio.to_thread(_triggers, triggers, node, params))
        if method == "inbox":
            return protocol.answer(frame["id"], await asyncio.to_thread(_inbox, inbox, node, params))
        if method == "team_trust":
            marks, publish = team_trust or (None, lambda topic, payload: None)
            found = await asyncio.to_thread(team_trust_routes.answer, marks, publish, params, node)
            return protocol.answer(frame["id"], found)
        if method == "slash_commands":
            return protocol.answer(frame["id"], await asyncio.to_thread(slash_routes.answer, slash, params))
        if method == "chip_groups":
            return protocol.answer(frame["id"], await asyncio.to_thread(_chip_groups, chips, params))
        if method == "project_order":
            return protocol.answer(frame["id"], await asyncio.to_thread(_project_order, order, params))
        if method == "project_colours":
            return protocol.answer(frame["id"], await asyncio.to_thread(_project_colours, colours, params))
        text = await asyncio.to_thread(_team_tool, tools, node, params)
        return protocol.answer(frame["id"], {"text": text})
    except Exception as exc:  # noqa: BLE001 - every failure goes back to the node as its status
        if protocol.status_of(exc) == 502:
            logger.exception("%s's %s failed here", node, method)
        return protocol.failure(frame["id"], exc)
