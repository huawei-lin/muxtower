"""Guard rules (M1): the shipped dialogs whose answer must never be a usual approval. An overlay's new rule goes
below them unless the owner anchors it above; a rule above one, or one changed or disabled, is warned about."""

import logging
from typing import Any

from muxtower.runtimes.models import AgentState
from muxtower.runtimes.spec import RuleConfig

logger = logging.getLogger("muxtower.runtimes")


def guard_rules(rules: list[RuleConfig]) -> frozenset[str]:
    """The rules whose dialog must never get a usual approval (M1): a trust dialog, or one with its own `deny`,
    `hold_input` or `team_trust`."""
    return frozenset(
        r.name for r in rules if r.state == AgentState.NEEDS_TRUST or r.deny is not None or r.hold_input or r.team_trust
    )


def warn_guards(
    file: str,
    shipped: list[RuleConfig],
    order: list[str],
    merged: dict[str, dict[str, Any]],
    base: dict[str, Any],
    disabled: set[str],
) -> None:
    """M1: a WARNING for each rule above a guard rule it was not above as shipped (any new rule above one, a shipped
    rule the file moved above one), and each guard rule changed or disabled."""
    guards = guard_rules(shipped)
    shipped_at = {r.name: i for i, r in enumerate(shipped)}
    for i, name in enumerate(order):
        was = shipped_at.get(name) if name in base else None
        below = next((g for g in order[i + 1 :] if g in guards and (was is None or was > shipped_at[g])), None)
        if below is not None:
            logger.warning("%s: rule %s is above guard rule %s and can answer its dialog first", file, name, below)
    for name in sorted(guards):
        if name in disabled:
            logger.warning("%s: disables guard rule %s, a dialog that must never get a usual approval", file, name)
        elif name in merged and name in base and merged[name] != base[name]:
            logger.warning("%s: changes guard rule %s, a dialog that must never get a usual approval", file, name)
