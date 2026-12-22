"""What the owner is told of an incident: fixed English words, numbers (thousands always "1,204", whatever the
locale) and the daemon's name. Nothing in it comes from a request: an address is a parsed IP or `invalid`, and
no address is even named here (they are in `IncidentSummary.addresses`)."""

from muxtower.security.models import IncidentSummary


def addresses(incident: IncidentSummary) -> str:
    n = incident.addresses_distinct
    count = f"{n:,}+" if incident.addresses_capped else f"{n:,}"
    return f"{count} address" if n == 1 and not incident.addresses_capped else f"{count} addresses"


def duration(incident: IncidentSummary) -> str:
    end = incident.last_at
    minutes = max(1, round((end - incident.opened_at).total_seconds() / 60))
    hours, rest = divmod(minutes, 60)
    if not hours:
        return f"{rest} min"
    return f"{hours} h {rest} min" if rest else f"{hours} h"


def item_text(name: str, incident: IncidentSummary) -> str:
    """The Todo item's text, rewritten in place."""
    if incident.closed_at is not None:
        return (
            f"Ended: failed sign-ins on {name}: {incident.attempts:,} attempts from {addresses(incident)} over "
            f"{duration(incident)}; at most {incident.peak_10min:,} in 10 minutes."
        )
    return (
        f"Failed sign-ins on {name}: {incident.attempts_last_hour:,} attempts in the last hour from "
        f"{addresses(incident)} ({incident.attempts:,} since it began). muxtower blocks nothing; fail2ban or your "
        f"gate can. See Security history."
    )


def push_title(name: str) -> str:
    return f"Failed sign-ins on {name}"


def push_body(incident: IncidentSummary, first: bool) -> str:
    """The push when it opens (`first`), or reaches a step."""
    if first:
        return (
            f"{incident.attempts:,} failed attempts within 10 minutes from {addresses(incident)}. "
            "muxtower blocks nothing."
        )
    return f"Now {incident.attempts:,} failed attempts from {addresses(incident)}."


def audit_detail(incident: IncidentSummary, what: str) -> str:
    """The audit row's detail: `what` is open, step or close."""
    head = f"incident {incident.incident_id}"
    if what == "open":
        return f"{head}: {incident.attempts:,} failed attempts within 10 minutes from {addresses(incident)}"
    if what == "step":
        return f"{head}: {incident.attempts:,} failed attempts"
    return (
        f"{head}: {incident.attempts:,} failed attempts from {addresses(incident)} over {duration(incident)}; "
        f"peak {incident.peak_10min:,} in 10 minutes"
    )
