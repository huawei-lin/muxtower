"""The launch candidate may discover its tools, but cannot call them until promoted."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager

from muxtower.errors import Conflict
from muxtower.sessions.service import SessionService


class PendingStart:
    def __init__(self, sessions: SessionService, archive: Callable[[str], object]) -> None:
        self.sessions = sessions
        self.archive = archive
        self.session_id: str | None = None
        self._failed = False

    def retry_cleanup(self) -> None:
        """An archive that failed leaves the candidate blocked until the next ensure."""
        if not self._failed or self.session_id is None:
            return
        if record := self.sessions.repo.get(self.session_id):
            # Even if archiving fails, the failed launch's token must not survive a daemon restart.
            record.hook_token_hash = None
            self.sessions.repo.upsert(record)
            self.archive(self.session_id)
        self._failed = False
        self.session_id = None

    @contextmanager
    def starting(self) -> Iterator[str]:
        if self.session_id is not None:
            raise Conflict("a concierge start is already pending")
        self.session_id = self.sessions.new_id()
        try:
            yield self.session_id
        except BaseException:
            self._failed = True
            self.retry_cleanup()
            raise
        else:
            self.session_id = None
