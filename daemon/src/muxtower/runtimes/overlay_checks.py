"""What an overlay's merged data must pass before it runs: the tables that turn something on (D6), what confines
the concierge (always the shipped file's), the runtime as a whole (a value that fails is dropped, the shipped one
kept: D7, D10), and its patterns compiled."""

import copy
import logging
from typing import Any

from pydantic import ValidationError

from muxtower.runtimes.concierge_config import ConciergeConfig
from muxtower.runtimes.kinds import shipped_only
from muxtower.runtimes.merging import Merging, Report, at, put
from muxtower.runtimes.spec import (
    Runtime,
    RuntimeConfig,
    ServerConfig,
    StopConfig,
    _checked_choice_lines,
    _checked_launch,
    check_submit,
    without_bad_ghost,
)
from muxtower.sources.linked import LINKED_PROTOCOLS, pins_loopback
from muxtower.tokens.spec import checked_usage

logger = logging.getLogger("muxtower.runtimes")


def pinned_concierge(table: object, hooks: object, shipped: RuntimeConfig, file: str) -> object:
    """A runtime file's `[concierge]` for a shipped runtime, as it may be used: what confines it (`SHIPPED_ONLY`)
    the shipped file's whatever the file says, its arguments holding none of the reserved options, and none at all
    when the shipped runtime cannot host the concierge or the file changes its hooks (the guard is theirs)."""
    if not isinstance(table, dict):
        return table
    if shipped.concierge is None:
        logger.error(
            "ignoring [concierge] in runtime file %s: the shipped %s cannot host the concierge", file, shipped.name
        )
        return None
    if hooks != shipped.hooks:
        logger.error("ignoring [concierge] in runtime file %s: its hooks are not the shipped ones", file)
        return None
    from muxtower.concierge.launch import reserved  # noqa: PLC0415 - it imports the runtimes

    base = shipped.concierge.model_dump()
    out = dict(table)
    for key in ConciergeConfig.model_fields:
        if shipped_only(ConciergeConfig, key):
            if key in out and out[key] != base[key]:
                logger.error(
                    "ignoring concierge.%s in runtime file %s: what confines the concierge is the shipped file's",
                    key, file,
                )  # fmt: skip
            out[key] = base[key]
    for key in ("model_args", "instructions_args", "reachable_args"):
        args = out.get(key)
        if isinstance(args, list) and args != base[key]:
            if any(not isinstance(a, str) or reserved(a, base["reserved_args"]) is not None for a in args):
                logger.error(
                    "ignoring concierge.%s in runtime file %s: it holds an option the concierge reserves", key, file
                )
                out[key] = base[key]
    return out


def _server_ok(table: object, hooks: object) -> bool:
    try:
        server = ServerConfig.model_validate(table)
    except ValueError:
        return False
    protocol = LINKED_PROTOCOLS.get(server.protocol)
    return protocol is not None and pins_loopback(protocol, server.args) and not hooks


def check_tables(merged: dict[str, Any], shipped: dict[str, Any], user: dict[str, Any], m: Merging) -> None:
    """D6: a merged `[submit]`, `[stop]`, `[server]` or `[usage]` that fails: the owner's table is ignored, the
    shipped one kept."""

    def keep_shipped(key: str, why: str) -> None:
        logger.error("ignoring [%s] in runtime file %s: %s; the shipped one is kept", key, m.file, why)
        m.report.events.append(("D6", key))
        if key in shipped:
            merged[key] = copy.deepcopy(shipped[key])
        else:
            merged.pop(key, None)

    if isinstance(merged.get("submit"), dict) and "submit" in user:
        if isinstance(user["submit"], dict) and "ghost" in user["submit"]:
            shipped_submit = shipped.get("submit")
            fallback = shipped_submit.get("ghost") if isinstance(shipped_submit, dict) else None
            without_bad_ghost(merged["submit"], m.file, fallback)
        try:
            check_submit(merged["submit"])
        except ValueError:
            keep_shipped("submit", "it does not pass its checks")
    if isinstance(merged.get("stop"), dict) and "stop" in user:
        try:
            StopConfig.model_validate(merged["stop"])
        except ValueError:
            keep_shipped("stop", "it does not pass its checks")
    if "server" in user and merged.get("server") is not None and not _server_ok(merged["server"], merged.get("hooks")):
        keep_shipped("server", "a known protocol, its args giving 127.0.0.1, on a runtime without hooks")
    if "usage" in user and merged.get("usage") is not None:
        usage = checked_usage(merged["usage"], m.file)
        if usage is None:
            keep_shipped("usage", "it does not pass its checks")
        else:
            merged["usage"] = usage


def validated(merged: dict[str, Any], shipped: dict[str, Any], user: dict[str, Any], m: Merging) -> RuntimeConfig:
    """The merged runtime, each of the owner's values that fails dropped (the shipped one kept), logged; D7 for a
    label, D10 for anything else (which fails the whole file when it replaces)."""
    for _ in range(100):
        try:
            return RuntimeConfig.model_validate(merged)
        except ValidationError as exc:
            path = _culprit(exc, user)
            if path is None:
                path = next((p for p in ([k] for k in user) if _valid_without(merged, shipped, p)), None)
            if path is None:
                raise
            where = ".".join(path)
            logger.error("ignoring %s in runtime file %s: %s; the shipped value is kept", where, m.file, _why(exc))
            m.report.events.append(("D7" if path == ["label"] else "D10", where))
            put(merged, path, *at(shipped, path))
    raise ValueError("too many bad values")


def _culprit(exc: ValidationError, user: dict[str, Any]) -> list[str] | None:
    for error in exc.errors():
        loc = []
        for part in error["loc"]:
            if not isinstance(part, str):
                break
            loc.append(part)
        while loc and not at(user, loc)[0]:
            loc.pop()
        if loc:
            return loc
    return None


def _valid_without(merged: dict[str, Any], shipped: dict[str, Any], path: list[str]) -> bool:
    trial = copy.deepcopy(merged)
    put(trial, path, *at(shipped, path))
    try:
        RuntimeConfig.model_validate(trial)
    except ValidationError:
        return False
    return True


def _why(exc: ValidationError) -> str:
    first = exc.errors()[0]
    return str(first.get("msg", "invalid"))


def compiled(
    merged: dict[str, Any], shipped: Runtime, shipped_data: dict[str, Any], user: dict[str, Any], icon: Any, m: Merging
) -> Runtime:
    """The merged runtime with its patterns compiled; a pattern of the owner's that does not compile is dropped,
    the shipped value kept (D10: it failed the whole file before)."""
    for _ in range(100):
        config = _checked_launch(_checked_choice_lines(validated(merged, shipped_data, user, m), m.file), m.file)
        try:
            runtime = Runtime(config, f"{shipped.source}+user:{m.file}", icon, origins(config, m.report))
            runtime.shipped = shipped.config
            return runtime
        except ValueError as exc:
            # ScreenPattern says "<runtime>: <field>[i]: why"; rules were compiled as they merged.
            field_name = str(exc).split(": ")[1] if str(exc).count(": ") >= 2 else ""
            path = field_name.split("[")[0].split(".")
            while path and not at(user, path)[0]:
                path.pop()
            if not path:
                raise
            logger.error("ignoring %s in runtime file %s: %s; the shipped value is kept", ".".join(path), m.file, exc)
            m.report.events.append(("D10", ".".join(path)))
            put(merged, path, *at(shipped_data, path))
    raise ValueError("too many bad patterns")


def origins(config: RuntimeConfig, report: Report) -> dict[str, str]:
    whose = "user" if "rules" in report.replaced else "shipped"
    return {r.name: report.origins.get(r.name, whose) for r in config.rules}
