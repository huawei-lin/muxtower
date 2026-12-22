"""Pairing by request (`auth/requests.py`): what a device that is not paired asks, and what a paired one allows."""

import re
import unicodedata
from datetime import datetime
from enum import StrEnum
from typing import Annotated, Self

from pydantic import AfterValidator, BaseModel, Field, model_validator

from muxtower.auth.request_source import SourceKind
from muxtower.sessions.name_rules import CONTROLS

MAX_TARGETS = 32
Secret = Annotated[str, Field(min_length=16, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")]


def device_name(value: str) -> str:
    """Refuses control characters; drops format characters (bidi overrides, zero-width: Unicode Cf), which would
    make a name read as another; whitespace runs become one space."""
    if CONTROLS.search(value):
        raise ValueError("a device name holds no control characters or line breaks")
    shown = " ".join("".join(c for c in value if unicodedata.category(c) != "Cf").split())
    if not shown:
        raise ValueError("a device name needs a visible character")
    return shown


DeviceName = Annotated[str, Field(min_length=1, max_length=60), AfterValidator(device_name)]
_URL = re.compile(r"^https?://[^\s/?#@]+(/[^\s?#]*)?$")


def http_url(value: str | None) -> str | None:
    if value is not None and not _URL.match(value):
        raise ValueError("a target's url is an http(s) address without credentials, query or fragment")
    return value


class PairRequestState(StrEnum):
    PENDING = "pending"
    ALLOWED = "allowed"
    DENIED = "denied"


class PairTarget(BaseModel):
    """One daemon to pair with: a one-time code (`POST /v1/pair/claim` there), never a token."""

    url: Annotated[str | None, Field(max_length=2048), AfterValidator(http_url)] = Field(
        default=None, description="the daemon's address; null: the one the waiting device opened (the request's own)"
    )
    name: str | None = Field(default=None, max_length=60)
    code: str = Field(min_length=4, max_length=32)


class PairRequestCreate(BaseModel):
    device_name: DeviceName


class PairRequestCreated(BaseModel):
    """To the waiting device only. The QR carries `id` and `approve_secret` (in a URL fragment); `waiter_key` never
    leaves the waiting device: it alone reads the answer."""

    id: str
    approve_secret: str
    waiter_key: str
    short_code: str = Field(description="typed on a paired device instead of scanning, e.g. K7QM-3XPA")
    match_code: str = Field(description="four digits both screens show, to compare before allowing")
    expires_at: datetime


class PairRequestPoll(BaseModel):
    id: str = Field(max_length=64)
    waiter_key: Secret


class PairRequestStatus(BaseModel):
    state: PairRequestState
    expires_at: datetime = Field(description="when this answer stops being given")
    match_code: str
    device_name: str = Field(description="the name to pair with (the allowing device may have renamed it)")
    targets: list[PairTarget] | None = Field(default=None, description="once allowed: one code per daemon")


class PairRequestFind(BaseModel):
    """A paired device names a request: by its QR (`id` and `approve_secret`) or by its short code."""

    id: str | None = Field(default=None, max_length=64)
    approve_secret: Secret | None = None
    short_code: str | None = Field(default=None, min_length=4, max_length=32)

    @model_validator(mode="after")
    def one_way(self) -> Self:
        by_qr = self.id is not None or self.approve_secret is not None
        whole = self.id is not None and self.approve_secret is not None
        if (by_qr and (not whole or self.short_code is not None)) or (not by_qr and self.short_code is None):
            raise ValueError("give either id and approve_secret, or short_code")
        return self


class PairRequestView(BaseModel):
    """What a paired device is shown before it allows: everything here but `match_code` came from whoever made it."""

    id: str
    device_name: str = Field(description="as the waiting device named itself: untrusted")
    match_code: str
    source: str = Field(description="the client address the request came from")
    source_kind: SourceKind
    caution: str | None = Field(default=None, description="words the device shows before Allow, when set")
    state: PairRequestState
    created_at: datetime
    expires_at: datetime


class PairRequestAllow(BaseModel):
    id: str = Field(max_length=64)
    device_name: DeviceName | None = Field(default=None, description="the allowing device's name for it, if renamed")
    targets: list[PairTarget] = Field(default_factory=list, max_length=MAX_TARGETS - 1)


class PairRequestDeny(BaseModel):
    id: str = Field(max_length=64)
