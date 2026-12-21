"""Only replay model choices and restrictive plan mode.

The selected mode precedes defaults and prompts. Stop at the first unrecognized argument:
what follows could be prompt text. Other permission modes require a fresh explicit selection.
"""

from collections.abc import Sequence


def safe_options(args: Sequence[str], declared: list[str], *, replay: bool = False) -> list[str]:
    kept: list[str] = []
    seen_mode = False
    i = 0
    while i < len(args):
        if args[i] == "--dangerously-skip-permissions":
            if seen_mode:
                break
            seen_mode = True
            # mode_of reads the original selection for display. Only plan may be repeated.
            if not replay:
                kept.append(args[i])
            i += 1
            continue
        key, equals, value = args[i].partition("=")
        if key not in ("--model", "--effort", "--mode") or key not in declared:
            break  # including -i, -r, -- and attached short options
        if not equals:
            i += 1
            if i >= len(args):
                break
            value = args[i]
        if not value or value.startswith("-") or any(c.isspace() or not c.isprintable() for c in value):
            break
        if key == "--mode":
            if seen_mode or value not in ("plan", "accept-edits", "auto"):
                break
            seen_mode = True
            # mode_of reads the original selection for display. Only plan may be repeated.
            if not replay or value == "plan":
                kept.extend([key, value])
        else:
            kept.extend([args[i]] if equals else [key, value])
        i += 1
    return kept
