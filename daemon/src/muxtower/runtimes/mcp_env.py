"""The environment that connects a hookless agent to muxtower's MCP (`RuntimeConfig.mcp_env`), combined with the
value the session would inherit when the runtime says how (`RuntimeConfig.mcp_env_merge`)."""

import json
import logging
from collections.abc import Callable, Mapping
from typing import Any

from muxtower.runtimes.spec import RuntimeConfig, merge_path

logger = logging.getLogger(__name__)


def mcp_env(config: RuntimeConfig, mcp_url: str, inherited: Callable[[str], str | None]) -> dict[str, str]:
    """`config.mcp_env` with `{mcp_url}` filled in. A variable named in `config.mcp_env_merge` that the
    session would inherit (`inherited(name)`) is merged instead: the owner's JSON is kept, with muxtower's
    entries in place of theirs in the object at the merge path, so their other keys and servers stay. When
    theirs is no JSON object, or holds something other than an object on that path (`"mcp": null`), theirs is
    left as it is and muxtower's is not added (logged, never the value): dropping their configuration could
    drop rules they rely on, such as what the agent may do. Each template named in `mcp_env_merge` is a JSON
    object with an object on its path: checked when the runtime is loaded (`spec._checked_launch`)."""
    result = {}
    for key, template in config.mcp_env.items():
        ours = template.replace("{mcp_url}", mcp_url)
        path = config.mcp_env_merge.get(key)
        theirs = inherited(key) if path is not None else None
        if path is None or not theirs:
            result[key] = ours
            continue
        merged = _merged_json(theirs, json.loads(ours), merge_path(path))
        if merged is None:
            logger.warning(
                "%s: %s in the environment is no JSON object with an object at %r; it is kept as it is, without"
                " muxtower's MCP",
                config.name,
                key,
                path,
            )
            continue  # the session inherits theirs
        result[key] = merged
    return result


class _NotAnObject(Exception):
    """The owner's value holds something other than an object where muxtower's entries go."""


def _merged_json(theirs: str, ours: dict[str, Any], path: list[str]) -> str | None:
    try:
        their_value = json.loads(theirs)
    except ValueError:
        return None
    if not isinstance(their_value, dict):
        return None
    try:
        return json.dumps(_merge(their_value, ours, path))
    except _NotAnObject:
        return None


def _merge(theirs: dict[str, Any], ours: Mapping[str, Any], path: list[str]) -> dict[str, Any]:
    """`theirs` with `ours` in it: above the path's end, objects on the path merge; at its end, each of our
    entries replaces theirs of the same key whole. A value of theirs on the path that is no object (null, a
    list) is never replaced: `_NotAnObject`."""
    for key, value in ours.items():
        if path and key == path[0] and isinstance(value, dict) and key in theirs:
            below = theirs[key]
            if not isinstance(below, dict):
                raise _NotAnObject
            theirs[key] = _merge(below, value, path[1:])
        else:
            theirs[key] = value
    return theirs
