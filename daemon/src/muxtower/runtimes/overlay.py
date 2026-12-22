"""An owner's runtime file that names a shipped runtime overlays it: merged over the shipped file's TOML data,
field by field by each field's merge kind (`runtimes/kinds.py`), then checked as any runtime is. A bad value of
the owner's is dropped, logged, and the shipped one kept: it never takes the shipped runtime down.

`replace = ["rules", "menu.not_choices"]` makes those paths the file's own (no merge); `replace = true` (read in
`spec._load_dir`) makes the whole file replace the shipped runtime, as before overlays. What confines the
concierge (`SHIPPED_ONLY`) is always the shipped file's, in both."""

import copy
import logging
from importlib import resources
from pathlib import Path
from typing import Any

from muxtower.runtimes.concierge_config import ConciergeConfig
from muxtower.runtimes.icons import read_icon
from muxtower.runtimes.kinds import shipped_only
from muxtower.runtimes.merging import Merging, Report, at, merge, put
from muxtower.runtimes.migration import log_differences
from muxtower.runtimes.models import AgentState
from muxtower.runtimes.overlay_checks import check_tables, compiled, pinned_concierge
from muxtower.runtimes.replace import replace_paths
from muxtower.runtimes.spec import Runtime, without_needs_trust

logger = logging.getLogger("muxtower.runtimes")


def overlay_runtime(
    shipped: Runtime,
    shipped_data: dict[str, Any],
    user: dict[str, Any],
    directory: Path | resources.abc.Traversable,
    file: str,
) -> Runtime:
    """The shipped runtime with the owner's `file` (its TOML data `user`) over it. ValueError only when nothing of
    the file can be used (the caller keeps the shipped runtime)."""
    protected = frozenset(f"concierge.{k}" for k in ConciergeConfig.model_fields if shipped_only(ConciergeConfig, k))
    replaced = replace_paths(user.get("replace"), file, protected)
    given = {k: v for k, v in user.items() if k != "replace"}
    merged, report = merge(shipped, copy.deepcopy(shipped_data), given, file, replaced)
    m = Merging(file, replaced, report, shipped.config.rules)
    check_tables(merged, shipped_data, given, m)
    if "concierge" in merged:
        merged["concierge"] = pinned_concierge(merged["concierge"], merged.get("hooks"), shipped.config, file)
    if any(s == AgentState.NEEDS_TRUST for s in merged.get("auto_approve_states") or []):
        report.events.append(("D11", "auto_approve_states"))
    without_needs_trust(merged, file)
    icon = shipped.icon
    if "icon" in user:  # its own mark, read beside it; a bad one leaves the shipped mark
        own = read_icon(directory, user["icon"], file) if isinstance(user["icon"], str) else None
        if own is None:
            logger.error("ignoring icon in runtime file %s: the shipped mark is kept", file)
            report.events.append(("D7", "icon"))
            put(merged, ["icon"], *at(shipped_data, ["icon"]))
        else:
            icon = own
    runtime = compiled(merged, shipped, shipped_data, given, icon, m)
    _say(shipped, report)
    log_differences(shipped, given, runtime, report, directory, file)
    return runtime


def _say(shipped: Runtime, report: Report) -> None:
    """S3: one INFO line per overlay file, with each rule's origin."""
    rules = []
    changed = [n for n, o in report.origins.items() if o == "shipped+user"]
    if changed:
        rules.append("changed " + ", ".join(f"{n} (shipped+user)" for n in changed))
    if report.added:
        rules.append("added " + ", ".join(f"{n} (user, {w})" for n, w in report.added.items()))
    if report.disabled:
        rules.append("disabled " + ", ".join(report.disabled))
    parts = []
    if rules:
        parts.append("rules " + ", ".join(rules))
    if report.replaced:
        parts.append("replaced " + ", ".join(sorted(report.replaced)))
    fields = [f for f in report.fields if not f.startswith(("rules", "permission_modes"))]
    if fields:
        parts.append("fields " + ", ".join(fields))
    said = "; ".join(parts) if parts else "nothing changed"
    logger.info("%s overlays the shipped %s: %s", report.file, shipped.name, said)
    layout = shipped.config.layout
    old = [f for f in fields if f == "prompt" or (f == "submit.box" and layout and layout.typed)]
    if layout and old and not any(f.startswith("layout") for f in fields):
        logger.info(
            "%s sets %s, which only the dialog rules of %s still go by: where its input box is and what is typed in it"
            " comes from [layout]", report.file, " and ".join(old), shipped.name,
        )  # fmt: skip
