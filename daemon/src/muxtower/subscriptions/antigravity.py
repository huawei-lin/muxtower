"""Read quota groups from a successful `agy usage --json` result.

Only known public group names become labels. Neither an arbitrary bucket id nor any other output
(including account details and diagnostics) belongs in the report.
"""

from typing import Any

from muxtower.subscriptions.models import UsageWindow, WindowKind
from muxtower.subscriptions.parse import SESSION_SECONDS, WEEK_SECONDS, when

_GROUPS = {
    "gemini models": ("gemini", "Gemini"),
    "claude and gpt models": ("3p", "Claude & GPT"),
}


def antigravity_windows(reply: Any) -> list[UsageWindow]:
    if not isinstance(reply, dict) or reply.get("status") != "SUCCESS":
        return []
    command = reply.get("command")
    if not isinstance(command, dict) or command.get("name") != "usage":
        return []
    data = command.get("data")
    groups = data.get("groups") if isinstance(data, dict) else None
    if not isinstance(groups, list):
        return []
    found: dict[str, UsageWindow] = {}
    for group in groups:
        if not isinstance(group, dict):
            continue
        name, buckets = group.get("name"), group.get("buckets")
        known = _GROUPS.get(name.strip().lower()) if isinstance(name, str) else None
        if not known or not isinstance(buckets, list):
            continue
        for bucket in buckets:
            if window := _window(bucket, *known):
                if window.id in found:
                    return []  # ambiguous readings
                found[window.id] = window
    windows = list(found.values())
    if windows and all(w.model for w in windows):
        # A plan with only one recognized group still needs a primary figure in the compact chip.
        for window in windows:
            window.model = None
            if window.kind is WindowKind.WEEKLY_SCOPED:
                window.kind = WindowKind.WEEKLY
    return windows


def _window(bucket: Any, key: str, label: str) -> UsageWindow | None:
    if not isinstance(bucket, dict):
        return None
    period, remaining = bucket.get("window"), bucket.get("remaining_fraction")
    if period not in ("5h", "weekly") or isinstance(remaining, bool):
        return None
    if not isinstance(remaining, int | float) or not 0 <= remaining <= 1:
        return None
    # Do not announce a limit for a positive remainder that rounds to zero.
    used = 100.0 if remaining == 0 else min(99.9, round((1 - remaining) * 100, 1))
    session = period == "5h"
    kind = WindowKind.SESSION if session else WindowKind.WEEKLY
    primary = key == "gemini"
    if not primary and not session:
        kind = WindowKind.WEEKLY_SCOPED
    return UsageWindow(
        id=f"{key}-{period}",
        kind=kind,
        label=f"{'5-hour' if session else 'Week'}, {label}",
        model=None if primary else label,
        seconds=SESSION_SECONDS if session else WEEK_SECONDS,
        percent=used,
        resets_at=when(bucket.get("reset_time")),
    )
