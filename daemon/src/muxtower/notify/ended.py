"""Sessions that end on their own where the owner cannot see why: just after the owner declined their prompt
(an agent that exits when told no, as one does when its folder is not trusted), or while they waited to be
trusted (told no in their own terminal). Such a session is no longer listed, and had no conversation to keep
(archive = end + keep keeps one; nothing is made up for these): the owner is told instead, with the reason, as
the session's pushes say (`PushService.notify_ended`).

Any agent's, here or on a node: the hub sees every decline (`SessionDirectory.deny`) and every session that
goes, under the id it was listed with. One the owner archived or ended is not told: it is not gone on its own."""

import threading
import time
from collections.abc import Callable

from muxtower.notify.text import ended_text
from muxtower.runtimes.models import AgentState
from muxtower.sessions.models import Session

DECLINED_SECONDS = 60.0  # an end this soon after the owner said no to its prompt is what that no did


class EndedWatch:
    def __init__(self, publish: Callable[[str, object], None], clock: Callable[[], float] = time.monotonic) -> None:
        self.publish = publish
        self.clock = clock
        self._declined: dict[str, tuple[float, Session]] = {}  # what it asked, as the owner declined it
        self._lock = threading.Lock()

    def declined(self, asked: Session) -> None:
        """The owner said no to its prompt (deny), `asked` as it was then."""
        now = self.clock()
        with self._lock:
            self._declined = {s: v for s, v in self._declined.items() if now - v[0] < DECLINED_SECONDS}
            self._declined[asked.id] = (now, asked)

    def vanished(self, last: Session) -> None:
        """It went on its own (its pane closed), `last` as it was listed: told, when it went for a reason the
        owner would not see. Any thread; never waits (on a node's, the event loop)."""
        with self._lock:
            found = self._declined.pop(last.id, None)
        if found is not None and self.clock() - found[0] < DECLINED_SECONDS:
            self.publish(f"ended:{last.id}", ended_text(found[1], declined=True))
        elif last.state == AgentState.NEEDS_TRUST:
            self.publish(f"ended:{last.id}", ended_text(last, declined=False))
