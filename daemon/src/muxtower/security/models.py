"""Security incidents: a burst of failed credentials (401/403 for a wrong one) told as one incident, and the
security slice of the audit log (`docs/design.md` › Security incidents)."""

from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, Field

OPEN_AT = 10  # failures within WINDOW_SECONDS open an incident (per daemon, every kind and address)
WINDOW_SECONDS = 600
STEP_FACTOR = 10  # one more push at OPEN_AT * 10, * 100, …
QUIET_SECONDS = 3600  # an incident closes after this long with no failure
KEPT_ADDRESSES = 64  # addresses counted exactly per incident; later ones go to `other_attempts`
DISTINCT_CAP = 4096  # distinct addresses counted up to this many, then `addresses_capped`
SUMMARY_ADDRESSES = 8  # addresses in a summary (the Todo item's), most attempts first
KEPT_DAYS = 90  # incidents are deleted this long after they closed
WRITE_EVERY_SECONDS = 60.0  # an open incident is written (row, Todo item, node event) at most this often
INVALID_ADDRESS = "invalid"  # what an address that is no IP is counted as (never the text itself)


class FailureKind(StrEnum):
    """Which credential was wrong."""

    DEVICE_TOKEN = "device_token"  # noqa: S105 - a name, not a secret
    PAIR_CODE = "pair_code"
    WAITER_KEY = "waiter_key"
    SESSION_TOKEN = "session_token"  # noqa: S105 - a name, not a secret
    NODE_TOKEN = "node_token"  # noqa: S105 - a name, not a secret
    OTHER = "other"  # a 401/403 no handler classified: counted (fails closed) and logged once per route


class NotAGuess(StrEnum):
    """Why a 401/403 the daemon answers is not counted. The status sent stays what it is."""

    NO_CREDENTIAL = "no_credential"  # nothing was presented: no guess
    STALE_OURS = "stale_ours"  # a credential this daemon made, for something that has ended
    ORIGIN = "origin"  # a WebSocket from an origin not allowed: configuration, not a credential
    RELAYED = "relayed"  # a node's refusal, passed on: says nothing about this caller's credential


Mark = FailureKind | NotAGuess


class AddressKind(StrEnum):
    """Where an address is: this machine, a private network, a tailnet, the internet (or no IP: `invalid`)."""

    THIS_MACHINE = "this_machine"
    PRIVATE = "private"
    TAILNET = "tailnet"
    INTERNET = "internet"
    INVALID = "invalid"


class IncidentState(StrEnum):
    OPEN = "open"
    CLOSED = "closed"


class AddressCount(BaseModel):
    address: str = Field(
        description="an IP address (IPv6 as its /64), or `invalid` for a forwarded address that is no IP"
    )
    kind: AddressKind
    via_proxy: bool = Field(description="read from X-Forwarded-For, sent by a trusted proxy")
    unforwarded: bool = Field(
        description="a trusted proxy sent no X-Forwarded-For: this is the proxy's address, the client is unknown"
    )
    attempts: int
    first_at: datetime
    last_at: datetime


class KindCount(BaseModel):
    kind: FailureKind
    attempts: int


class IncidentSummary(BaseModel):
    """An incident as the owner's Todo item shows it (`InboxItem.security`)."""

    daemon: str | None = Field(default=None, description="the node it happened on; null: the daemon serving this")
    incident_id: int
    state: IncidentState
    opened_at: datetime
    last_at: datetime = Field(description="the latest failed attempt")
    closed_at: datetime | None = None
    attempts: int = Field(description="failed attempts since it opened")
    attempts_last_hour: int
    peak_10min: int = Field(description="the most failed attempts in any 10 minutes of it")
    peak_at: datetime
    addresses: list[AddressCount] = Field(description=f"at most {SUMMARY_ADDRESSES}, most attempts first")
    addresses_distinct: int
    addresses_capped: bool = Field(description=f"more than {DISTINCT_CAP} distinct addresses: the count stops there")
    other_attempts: int = Field(description=f"attempts from addresses past the first {KEPT_ADDRESSES}")


class SecurityIncident(IncidentSummary):
    """An incident in full: every address kept (up to 64) and the attempts by kind."""

    addresses: list[AddressCount] = Field(
        description=f"every address kept, up to {KEPT_ADDRESSES}, most attempts first"
    )
    by_kind: list[KindCount]


class SecurityIncidents(BaseModel):
    incidents: list[SecurityIncident] = Field(description="newest first")
    next_before: int | None = Field(description="the `before` for the next page; null: no more")


class SecurityAction(StrEnum):
    """The audit actions that are security events. Anything else is never served."""

    INCIDENT_OPEN = "security-incident-open"
    INCIDENT_STEP = "security-incident-step"
    INCIDENT_CLOSE = "security-incident-close"
    PAIRED = "paired"
    PAIR_CODE = "pair-code"
    REVOKE_DEVICE = "revoke-device"
    ASKED = "asked"  # a command's request waiting for a device (`asked pair-code`, …): its action follows
    ALLOWED = "allowed"
    DENIED = "denied"
    ALLOWED_PAIR_REQUEST = "allowed pair request"
    HUB_JOINED = "hub-joined"
    HUB_LEFT = "hub-left"
    NODE_JOINED = "node-joined"
    NODE_REMOVED = "node-removed"
    DIRECT_TOKEN = "direct-token"  # noqa: S105 - a name, not a secret
    DIRECT_TOKEN_REVOKED = "direct-token-revoked"  # noqa: S105 - a name, not a secret


# Exact audit actions served, and the prefix (with its space) of `asked <what the command asked>`.
EXACT_ACTIONS = frozenset(a.value for a in SecurityAction if a is not SecurityAction.ASKED)
ASKED_PREFIX = "asked "


class SecurityEvent(BaseModel):
    id: int
    at: datetime
    actor: str = Field(description="who did it: a device's name, `muxtower`, `hub`, a node's name")
    action: SecurityAction
    asked: str | None = Field(default=None, description="for `asked`: what the command asked")
    detail: str | None = Field(
        default=None,
        description="as the audit log wrote it. Untrusted: it may hold names a device or a node chose; show it as "
        "text",
    )
    incident_id: int | None = Field(default=None, description="for an incident's events: which")


class SecurityEvents(BaseModel):
    events: list[SecurityEvent] = Field(description="newest first")
    next_before: int | None = Field(description="the `before` for the next page; null: no more")
