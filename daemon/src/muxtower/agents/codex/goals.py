"""The same display label for a goal from a terminal's store or an app-server thread."""

import re

_STATUS = {
    "active": "",
    "paused": "Paused · ",
    "blocked": "Blocked · ",
    "usageLimited": "Usage limited · ",
    "budgetLimited": "Budget limited · ",
}
_CONTROL = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|[\x00-\x1f\x7f-\x9f]")


def goal_label(status: object, objective: object) -> str | None:
    if not isinstance(status, str) or not isinstance(objective, str):
        return None
    prefix = _STATUS.get(status.replace("_limited", "Limited"))
    if prefix is None:  # completed or unknown
        return None
    text = " ".join(_CONTROL.sub(" ", objective[:2048]).split())
    return (prefix + text)[:512] if text else None
