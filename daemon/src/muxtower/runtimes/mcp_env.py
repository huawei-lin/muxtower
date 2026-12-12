"""The environment that connects a hookless agent to muxtower's MCP (`RuntimeConfig.mcp_env`), combined with the
value the session would inherit when the runtime says how (`RuntimeConfig.mcp_env_merge`)."""

import json
import logging
from collections.abc import Callable, Mapping
from typing import Any

from muxtower.runtimes.spec import RuntimeConfig

logger = logging.getLogger(__name__)


def mcp_env(config: RuntimeConfig, mcp_url: str, inherited: Callable[[str], str | None]) -> dict[str, str]:
    """`config.mcp_env` with `{mcp_url}` filled in. A variable named in `config.mcp_env_merge` that the
    session would inherit (`inherited(name)`) is merged instead: the owner's JSON is kept, with muxtower's
    entries in place of theirs in the object at the merge path, so their other keys and servers stay. When
    theirs is no JSON object, theirs is left as it is and muxtower's is not added (logged, never the value):
    dropping their configuration could drop rules they rely on, such as what the agent may do."""
    result = {}
    for key, template in config.mcp_env.items():
        ours = template.replace("{mcp_url}", mcp_url)
        path = config.mcp_env_merge.get(key)
        theirs = inherited(key) if path is not None else None
        if path is None or not theirs:
            result[key] = ours
            continue
        merged = _merged_json(theirs, ours, [part for part in path.split(".") if part])
        if merged is None:
            logger.warning(
                "%s: %s in the environment is no JSON object; it is kept as it is, without muxtower's MCP",
                config.name,
                key,
            )
            continue  # the session inherits theirs
        result[key] = merged
    return result


def _merged_json(theirs: str, ours: str, path: list[str]) -> str | None:
    try:
        their_value, our_value = json.loads(theirs), json.loads(ours)
    except ValueError:
        return None  # an unreadable shipped template is the same: theirs is left alone
    if not isinstance(their_value, dict) or not isinstance(our_value, dict):
        return None
    return json.dumps(_merge(their_value, our_value, path))


def _merge(theirs: dict[str, Any], ours: Mapping[str, Any], path: list[str]) -> dict[str, Any]:
    """`theirs` with `ours` in it: above the path's end, objects on the path merge; at its end, each of our
    entries replaces theirs of the same key whole."""
    for key, value in ours.items():
        below = theirs.get(key)
        if path and key == path[0] and isinstance(value, dict) and isinstance(below, dict):
            theirs[key] = _merge(below, value, path[1:])
        else:
            theirs[key] = value
    return theirs
