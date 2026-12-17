"""Where the entries of an ordered keyed list end up when an owner's runtime file overlays the shipped one
(`runtimes/overlay.py`): rules, whose order is meaning (the first match wins), and permission modes. Names only:
the entries themselves are merged elsewhere.

Deterministic, in three steps (docs/agents.md › Runtime files):
1. a skeleton of the shipped entries: those the file names in its order, each other one next to its nearest
   shipped neighbour already placed;
2. each run of consecutive new entries in the file goes as one block before the shipped entry that follows it
   there, else after the one before it, else to the default slot (right after the last guard rule); a run whose
   neighbour would lift it above a guard goes to the default slot too, when the file names no guard and the run
   has no explicit anchor (M1');
3. `before` / `after` move an entry next to the one it names."""

from collections.abc import Sequence
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Entry:
    """One entry of the owner's file, in file order: its key, and an explicit anchor if it has one."""

    name: str
    before: str | None = None
    after: str | None = None

    @property
    def anchored(self) -> bool:
        return self.before is not None or self.after is not None


@dataclass
class Placed:
    order: list[str]
    # Why a run was not put next to its file neighbour (M1'), and anchors naming no entry: logged by the caller.
    notes: list[str] = field(default_factory=list)
    unknown_anchors: list[tuple[str, str]] = field(default_factory=list)
    # Where each new entry went, said in the start line: "after workspace-trust".
    where: dict[str, str] = field(default_factory=dict)


def skeleton(shipped: Sequence[str], named: Sequence[str]) -> list[str]:
    """Step 1: the shipped entries the file names, in its order, and every other shipped entry right after its
    nearest shipped predecessor already placed (else right before its nearest successor placed)."""
    placed = [name for i, name in enumerate(named) if name in shipped and name not in named[:i]]
    if not placed:
        return list(shipped)
    for i, name in enumerate(shipped):
        if name in placed:
            continue
        before = next((p for p in reversed(shipped[:i]) if p in placed), None)
        if before is not None:
            placed.insert(placed.index(before) + 1, name)
            continue
        after = next(p for p in shipped[i + 1 :] if p in placed)  # some shipped entry is placed: one exists
        placed.insert(placed.index(after), name)
    return placed


def place(shipped: Sequence[str], entries: Sequence[Entry], guards: frozenset[str] = frozenset()) -> Placed:
    """The final order of `shipped` (disabled ones already left out) with the file's `entries` placed."""
    shipped_set = set(shipped)
    order = skeleton(shipped, [e.name for e in entries if e.name in shipped_set])
    result = Placed(order)
    names_guard = any(e.name in guards for e in entries)

    def default_slot() -> int:
        return max((i + 1 for i, name in enumerate(order) if name in guards), default=0)

    def above_guard(at: int) -> bool:
        return any(name in guards for name in order[at:])

    # Step 2: runs of consecutive new entries, each inserted as a block.
    runs: list[tuple[int, int]] = []
    start: int | None = None
    for i, entry in enumerate([*entries, None]):
        new = entry is not None and entry.name not in shipped_set
        if new and start is None:
            start = i
        elif not new and start is not None:
            runs.append((start, i))
            start = None
    defaults = 0  # runs put in the default slot, in file order
    for first, end in runs:
        run = [e.name for e in entries[first:end]]
        follower = entries[end].name if end < len(entries) else None
        leader = entries[first - 1].name if first > 0 else None
        if follower is not None:
            at, said = order.index(follower), f"before {follower}"
        elif leader is not None:
            at, said = order.index(leader) + 1, f"after {leader}"
        else:
            at, said = None, ""
        anchored = any(e.anchored for e in entries[first:end])
        if at is not None and above_guard(at) and not names_guard and not anchored:
            neighbour = follower or leader
            result.notes.append(f"rule {run[0]}: placed after the guard rules, not next to {neighbour}")
            at = None
        if at is None:
            slot = default_slot()
            at = slot + defaults
            said = f"after {order[slot - 1]}" if slot else "first"
            defaults += len(run)
        order[at:at] = run
        for name in run:
            result.where[name] = said

    # Step 3: explicit anchors, in file order.
    for entry in entries:
        for target, offset, word in ((entry.before, 0, "before"), (entry.after, 1, "after")):
            if target is None:
                continue
            if target not in order or target == entry.name or entry.name not in order:
                result.unknown_anchors.append((entry.name, target))
                continue
            order.remove(entry.name)
            order.insert(order.index(target) + offset, entry.name)
            result.where[entry.name] = f"{word} {target}"
            break  # `before` wins when both are given
    return result
