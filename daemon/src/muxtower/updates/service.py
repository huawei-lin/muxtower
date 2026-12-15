"""Telling the owner of an install that a newer muxtower is out, without nagging (releases come several a day).

The hub (or a daemon on its own; never a node, which follows its hub: `hub.update`) asks PyPI at most once a
day, while `updates.check` is on, and the list of important releases only when PyPI has a newer one. A failure
(no internet) is silent: the attempt counts for the day, and what was learned before stays.

A notice shows only when a newer final release exists and either the installed one was released at least
7 days ago, or a newer one is marked important (security, data loss). Dismissing it hides it for 7 days, or
until a release marked important comes out after the newest one at the time. Never a push: the app shows a
line on the hub's row and a dot on Daemons."""

import asyncio
import logging
import threading
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from muxtower import __version__
from muxtower.errors import Unavailable
from muxtower.nodes.update import newer
from muxtower.updates.install import Install
from muxtower.updates.models import ImportantRelease, UpdateNotice
from muxtower.updates.ports import Known, KnownStore, ReleasesPort
from muxtower.updates.releases import important_releases, pypi_releases

logger = logging.getLogger("muxtower.updates")

ASK_EVERY = timedelta(days=1)
CHECK_NOW_EVERY = timedelta(minutes=1)  # "Check for updates" asks at most this often; inside it, the last answer
STALE_AFTER = timedelta(hours=1)  # the hub's Machines page asks again when the last ask is older (`stale`)
QUIET_FOR = timedelta(days=7)  # an installed release younger than this is left alone
DISMISS_FOR = timedelta(days=7)
TICK_SECONDS = 3600.0
CHANGES_URL = "https://pypi.org/project/muxtower/#history"


def _newest(versions: list[str]) -> str:
    top = versions[0]
    for v in versions[1:]:
        top = v if newer(v, top) else top
    return top


class UpdateCheck:
    def __init__(
        self, releases: ReleasesPort, store: KnownStore, enabled: Callable[[], bool], install: Install,
        installed: str = __version__, clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:  # fmt: skip
        self.releases = releases
        self.store = store
        self.enabled = enabled  # blocking (whether this daemon is a node is read from its file)
        self.install = install
        self.installed = installed
        self.clock = clock
        self._lock = threading.Lock()  # one ask or dismissal at a time
        self._wake: asyncio.Event | None = None
        self._loop: asyncio.AbstractEventLoop | None = None

    # --- asking (blocking) ---------------------------------------------------------------------

    def tick(self) -> None:
        """Asks PyPI when it is on and a day has passed since the last attempt; silent on failure."""
        self._ask_if_older(ASK_EVERY)

    def check_now(self) -> None:
        """Asks PyPI now, the owner having asked (`POST /v1/update/check`): at most once a minute, so a second press
        inside it gives the last answer. The day's schedule goes on from this ask."""
        self._ask_if_older(CHECK_NOW_EVERY)

    def stale(self) -> bool:
        """Whether the last ask is over an hour old (or there was none): the hub's Machines page then checks."""
        if not self.enabled():
            return False
        asked = self.store.load().asked_at
        return asked is None or self.clock() - asked >= STALE_AFTER

    def checked(self) -> tuple[datetime | None, datetime | None]:
        """When it last asked, and when PyPI last answered."""
        known = self.store.load()
        return known.asked_at, known.answered_at

    def _ask_if_older(self, every: timedelta) -> None:
        if not self.enabled():
            return
        with self._lock:
            known = self.store.load()
            now = self.clock()
            if known.asked_at is not None and now - known.asked_at < every:
                return
            known.asked_at = now
            try:
                releases = pypi_releases(self.releases.pypi())
            except Unavailable as exc:
                logger.debug("update check: %s", exc)  # no internet is no news
                self.store.save(known)
                return
            known.answered_at = now
            if releases:
                known.releases = releases
            if any(newer(v, self.installed) for v in known.releases):
                try:
                    known.important = important_releases(self.releases.important())
                except Unavailable as exc:
                    logger.debug("update check: %s", exc)  # the last list stays
            self.store.save(known)

    async def run_loop(self) -> None:
        self._loop, self._wake = asyncio.get_running_loop(), asyncio.Event()
        while True:
            self._wake.clear()
            await asyncio.to_thread(self.tick)
            try:
                await asyncio.wait_for(self._wake.wait(), TICK_SECONDS)
            except TimeoutError:
                pass

    def wake(self) -> None:
        """From any thread: look now (the setting was turned on); still at most once a day."""
        if self._loop is not None and self._wake is not None:
            self._loop.call_soon_threadsafe(self._wake.set)

    # --- what to say (blocking: reads the store) -------------------------------------------------

    def notice(self) -> UpdateNotice | None:
        if not self.enabled():
            return None
        return self.notice_from(self.store.load(), self.clock())

    def latest(self) -> str | None:
        """The newest final release newer than this one, whatever its age or a dismissal (the hub page's button)."""
        if not self.enabled():
            return None
        later = [v for v in self.store.load().releases if newer(v, self.installed)]
        return _newest(later) if later else None

    def notice_from(self, known: Known, now: datetime) -> UpdateNotice | None:
        later = [v for v in known.releases if newer(v, self.installed)]
        if not later:
            return None
        latest = _newest(later)
        marked = [v for v in later if v in known.important]
        important = None
        if marked:
            top = _newest(marked)
            important = ImportantRelease(version=top, reason=known.important[top])
        released = known.releases.get(self.installed)
        aged = released is not None and now - released >= QUIET_FOR
        if not (aged or important):
            return None
        if known.dismissed_at is not None and now - known.dismissed_at < DISMISS_FOR:
            if not any(newer(v, known.dismissed_latest) for v in marked):
                return None
        return UpdateNotice(
            latest=latest, installed=self.installed, latest_released_at=known.releases[latest],
            installed_released_at=released, important=important, install=self.install.kind,
            commands=list(self.install.commands), changes_url=CHANGES_URL,
        )  # fmt: skip

    def dismiss(self) -> str | None:
        """Hides the notice for 7 days (or until a newer important release); the version it was about."""
        with self._lock:
            known = self.store.load()
            shown = self.notice_from(known, self.clock())
            if shown is None:
                return None
            known.dismissed_at, known.dismissed_latest = self.clock(), shown.latest
            self.store.save(known)
            return shown.latest
