"""What the `muxtower` command asks that the owner confirms on a device, once a device was ever paired here
(`auth/latch.py`): a pairing code, joining or leaving a hub, revoking a device. Any process of the owner's can read
the command's token, an agent's too, and each of these would hand out or take away the owner's own access.

Asked, it waits (`CONFIRM_SECONDS`): one Inbox item and a push say what it does (a pairing code's own code, so the
owner matches it to the terminal) and to allow it only when at this machine's terminal now. A device allows it (it
is done then, by the daemon) or denies it; the command reads how it went. Kept in memory: a restart forgets what
waits, and the command is told to ask again."""

import logging
import secrets
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import StrEnum

from pydantic import BaseModel, Field

from muxtower.errors import Conflict, NotFound

logger = logging.getLogger("muxtower")

CONFIRM_SECONDS = 300


class CliAction(StrEnum):
    PAIR_CODE = "pair_code"
    JOIN_HUB = "join_hub"
    LEAVE_HUB = "leave_hub"
    REVOKE_DEVICE = "revoke_device"


class ConfirmationState(StrEnum):
    PENDING = "pending"
    ALLOWED = "allowed"  # allowed, and done
    FAILED = "failed"  # allowed, but doing it failed (`error`)
    DENIED = "denied"
    EXPIRED = "expired"


class CliConfirmation(BaseModel):
    id: str
    action: CliAction
    what: str = Field(description="what it does, said for the owner")
    code: str | None = Field(
        default=None,
        description="a pairing code's: in the 202 to the command that asked, and to a device (to match the "
        "terminal's); never to the command's token after, nor in the Inbox or a push",
    )
    state: ConfirmationState
    created_at: datetime
    expires_at: datetime
    error: str | None = Field(default=None, description="why doing it failed, once allowed")


@dataclass
class _Asked:
    view: CliConfirmation
    do: Callable[[], object]
    item: int | None = None  # its Inbox item
    lock: threading.Lock = field(default_factory=threading.Lock)


def _timer(seconds: float, run: Callable[[], None]) -> None:
    timer = threading.Timer(seconds, run)
    timer.daemon = True
    timer.start()


class CliConfirmations:
    def __init__(
        self,
        tell: Callable[[str, str], int | None],
        settle: Callable[[int], None],
        changed: Callable[[], None] = lambda: None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        later: Callable[[float, Callable[[], None]], None] | None = None,
    ) -> None:
        self.tell = tell  # (title, text): the owner's Inbox item and push; its item id
        self.settle = settle  # its Inbox item is done
        self.changed = changed
        self.clock = clock
        self._asked: dict[str, _Asked] = {}
        self._lock = threading.Lock()
        # Runs `sweep` once it may have expired: its Inbox item is settled then, not left as an Allow that answers
        # "expired" (the command that asked may be gone). A timer thread unless a test says otherwise.
        self.later = later or _timer

    def sweep(self) -> None:
        """Expires what is past its time, settling its Inbox item."""
        with self._lock:
            every = list(self._asked.values())
        for asked in every:
            with asked.lock:
                self._expire(asked)

    def ask(self, action: CliAction, what: str, do: Callable[[], object], code: str | None = None) -> CliConfirmation:
        now = self.clock()
        view = CliConfirmation(
            id=secrets.token_urlsafe(9), action=action, what=what, code=code, state=ConfirmationState.PENDING,
            created_at=now, expires_at=now + timedelta(seconds=CONFIRM_SECONDS),
        )  # fmt: skip
        asked = _Asked(view, do)
        with self._lock:
            self._asked[view.id] = asked
        title = "Allow the muxtower command?"
        text = (
            f"The muxtower command on this machine asks to {what}. Allow it only if you are at this machine's "
            "terminal now and asked for it yourself: an agent there can ask too. Allow or deny it in the app's Inbox."
        )
        try:
            asked.item = self.tell(title, text)
        except Exception:
            logger.exception("could not tell the owner about the muxtower command's %s", action)
        self.later(CONFIRM_SECONDS + 1, self.sweep)
        self.changed()
        return view

    def _expire(self, asked: _Asked) -> None:
        if asked.view.state is ConfirmationState.PENDING and self.clock() >= asked.view.expires_at:
            asked.view = asked.view.model_copy(update={"state": ConfirmationState.EXPIRED})
            self._settle(asked)

    def _settle(self, asked: _Asked) -> None:
        if asked.item is not None:
            try:
                self.settle(asked.item)
            except Exception:
                logger.exception("could not mark the confirmation's Inbox item %s done", asked.item)
        self.changed()

    def _find(self, confirmation_id: str) -> _Asked:
        with self._lock:
            asked = self._asked.get(confirmation_id)
            # What was decided long ago is forgotten (a day): the command read it long since.
            stale = [k for k, a in self._asked.items() if self.clock() - a.view.expires_at > timedelta(days=1)]
            for key in stale:
                self._asked.pop(key, None)
        if asked is None:
            raise NotFound("no such confirmation: the daemon may have restarted; ask again")
        return asked

    def get(self, confirmation_id: str) -> CliConfirmation:
        asked = self._find(confirmation_id)
        with asked.lock:
            self._expire(asked)
            return asked.view

    def pending(self) -> list[CliConfirmation]:
        with self._lock:
            every = list(self._asked.values())
        out = []
        for asked in every:
            with asked.lock:
                self._expire(asked)
                if asked.view.state is ConfirmationState.PENDING:
                    out.append(asked.view)
        return sorted(out, key=lambda v: v.created_at)

    def decide(self, confirmation_id: str, allow: bool) -> CliConfirmation:
        """A device's answer: allowed, it is done now (its failure said in `error`)."""
        asked = self._find(confirmation_id)
        with asked.lock:
            self._expire(asked)
            if asked.view.state is not ConfirmationState.PENDING:
                raise Conflict(f"it is {asked.view.state.value} already")
            state, error = ConfirmationState.DENIED, None
            if allow:
                try:
                    asked.do()
                    state = ConfirmationState.ALLOWED
                except Exception as exc:  # noqa: BLE001 - said to the command and the device; the daemon goes on
                    state, error = ConfirmationState.FAILED, str(exc) or type(exc).__name__
            asked.view = asked.view.model_copy(update={"state": state, "error": error})
            self._settle(asked)
            return asked.view
