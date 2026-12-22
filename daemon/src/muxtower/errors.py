"""Domain errors. Services raise these; app.py maps them to HTTP status codes."""

from enum import StrEnum

from pydantic import BaseModel

from muxtower.security.models import Mark


class ConflictCode(StrEnum):
    AGENT_LOGIN_MISSING = "agent_login_missing"
    AGENT_LOGIN_EXPIRED = "agent_login_expired"
    AGENT_LOGIN_UNREADABLE = "agent_login_unreadable"
    ACCOUNT_UNAVAILABLE = "account_unavailable"
    ACCOUNT_MISMATCH = "account_mismatch"
    RECOVERY_INCOMPLETE = "recovery_incomplete"
    INPUT_BOX_TAKEN = "input_box_taken"
    INPUT_DISABLED = "input_disabled"


class LoginConflict(BaseModel):
    runtime: str
    account_id: str | None
    machine: str
    login_command: str


class ConflictDetail(BaseModel):
    detail: str
    code: ConflictCode | None = None
    login: LoginConflict | None = None


class RecoveryFailure(BaseModel):
    session_id: str
    error: ConflictDetail


class RecoveryConflict(BaseModel):
    started: list[str]
    failures: list[RecoveryFailure]


class ConflictResponse(ConflictDetail):
    recovery: RecoveryConflict | None = None


class NotFound(Exception):
    pass


class Invalid(Exception):
    pass


class Conflict(Exception):
    def __init__(self, detail: str, *, code: ConflictCode | None = None, login: LoginConflict | None = None) -> None:
        super().__init__(detail)
        self.response = ConflictResponse(detail=detail)
        if code is not None:
            self.response.code = code
        if login is not None:
            self.response.login = login


class Forbidden(Exception):
    def __init__(self, detail: str = "", mark: Mark | None = None) -> None:
        super().__init__(detail)
        self.mark = mark  # what the 403 means to the incident count (`security/middleware.py`)


class Unauthorized(Exception):
    """A credential was presented and is wrong. The only domain error that answers 401, so fail2ban-style
    log watchers can treat 401/403 as "someone is guessing" (see README > Security model). `mark` says which
    credential, or why it is no guess (`security/middleware.py`); none counts as `other`."""

    def __init__(self, detail: str = "", mark: Mark | None = None) -> None:
        super().__init__(detail)
        self.mark = mark


class TooManyRequests(Exception):
    def __init__(self, detail: str = "too many requests", *, retry_after: int | None = None) -> None:
        super().__init__(detail)
        self.retry_after = retry_after  # seconds, sent as Retry-After when known


class TooLarge(Exception):
    """A body past what the daemon takes (413)."""


class Gone(Exception):
    """What was asked for was there and is no longer (a file a conversation showed, since deleted): 410."""


class NotMedia(Exception):
    """A file that is not an image or a video by its content, whatever its name says (415)."""


class Unavailable(Exception):
    """A service the daemon depends on (outside tmux) failed or could not be reached."""


class NotSent(Unavailable):
    """Unavailable before anything was asked (a node's link to its hub was down): nothing was done there."""


class LoginExpired(Unavailable):
    """The Claude login on the daemon's machine is missing or no longer works: only logging in again there
    (`claude /login`) brings it back."""


# The status each domain error answers with (serving.py adds an adapter's own, such as tmux's).
# 503, not 502: Cloudflare (a tunnel) swaps an origin's 502 for its own page, and the reason is lost.
STATUSES: tuple[tuple[type[Exception], int], ...] = (
    (NotFound, 404), (Invalid, 400), (Conflict, 409), (Forbidden, 403), (Unauthorized, 401),
    (TooManyRequests, 429), (TooLarge, 413), (Gone, 410), (NotMedia, 415), (Unavailable, 503),
)  # fmt: skip


def status_of(error: Exception) -> int:
    """The status a request failing with `error` answers: 500 for one that is not a domain error."""
    return next((status for kind, status in STATUSES if isinstance(error, kind)), 500)


class BoxTaken(Conflict):
    """The agent's input box holds text (a draft, a message not sent): nothing is typed after it. Its code crosses
    a node's link, where the class does not (`ConflictCode.INPUT_BOX_TAKEN`)."""

    def __init__(self, detail: str) -> None:
        super().__init__(detail, code=ConflictCode.INPUT_BOX_TAKEN)


def box_taken(exc: Exception) -> bool:
    return isinstance(exc, Conflict) and exc.response.code is ConflictCode.INPUT_BOX_TAKEN


class InputDisabled(Conflict):
    """The agent's input box shows and takes no message now (`Runtime.input_disabled`): nothing is typed into it. Told
    across a node's link by its code, as `BoxTaken`."""

    def __init__(self) -> None:
        super().__init__("the agent's input box takes no messages now", code=ConflictCode.INPUT_DISABLED)


def input_disabled(exc: Exception) -> bool:
    return isinstance(exc, Conflict) and exc.response.code is ConflictCode.INPUT_DISABLED
