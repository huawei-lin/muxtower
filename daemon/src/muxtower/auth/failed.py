"""Failed tokens limited per address (`docs/design.md` › Auth › Failed tokens).

An address (IPv6: its /64) that presented `attempts` different wrong tokens within the window is limited until the
oldest of them has left it. Meanwhile whatever fails there is answered 429 with Retry-After, the same for every
credential (`security/middleware.py` sends it), and the one kind of token a person wrote, so could be guessed
(`TokenService` `guessable`), is not even compared, unless it already worked from that address. The tokens muxtower
generated, and the stream cookies it signed, are checked as ever: nobody guesses those, so the owner's devices, nodes
and sessions work at an address someone floods, after a restart too.

Different tokens, not attempts: a revoked device that keeps trying is one guess. To tell them apart a digest of each
is held, 8 bytes under a key made at each start, in memory only and for the window only: never stored, logged or shown.

Never limited: a client nobody can tell (loopback, a trusted proxy that named none, `invalid`, `unknown`), as every
stranger would share that one key with the owner. Pure, in bounded memory, under one short lock."""

import hashlib
import logging
import secrets
import threading
import time
from collections import OrderedDict
from collections.abc import Callable

from starlette.requests import HTTPConnection

from muxtower.auth.presented import presented
from muxtower.config import FailedTokenSettings
from muxtower.net import ClientAddress
from muxtower.security.windows import address_key

ADDRESSES_CAP = 2048  # addresses with failures; past it, the one with no new failure for longest is forgotten
WORKED_CAP = 1024  # addresses a guessable token worked from; past it, the one not used for longest is forgotten
LOG_EVERY_SECONDS = 60.0  # one warning at most, whatever the number of addresses

# One-item lists the middleware puts in the scope: the wait decided for a request, and the place it holds while its
# token is compared.
HELD_KEY = "muxtower.auth_held"
PLACE_KEY = "muxtower.auth_place"
ENDED_KEY = "muxtower.auth_ended"  # as they are: filled once the request is over
BUSY_SECONDS = 1  # the wait when every place left is held by a comparison under way

logger = logging.getLogger("muxtower")


class _Address:
    """One address's wrong tokens: digest -> when it was first presented, oldest first."""

    __slots__ = ("told_at", "tokens")

    def __init__(self) -> None:
        self.tokens: OrderedDict[bytes, float] = OrderedDict()
        self.told_at: float | None = None


class FailedTokens:
    def __init__(
        self, addresses: ClientAddress, settings: FailedTokenSettings, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self.addresses = addresses
        self.enabled = settings.enabled
        self.attempts = settings.attempts
        self.window = float(settings.window_seconds)
        self.clock = clock
        self._salt = secrets.token_bytes(32)
        self._lock = threading.Lock()
        self._failed: OrderedDict[str, _Address] = OrderedDict()  # the oldest newest failure first
        self._worked: OrderedDict[str, None] = OrderedDict()
        # Places held by comparisons under way: address -> digest -> requests presenting it. A burst could otherwise
        # have any number compared before the first is counted.
        self._places: dict[str, dict[bytes, int]] = {}
        self._logged_at: float | None = None

    def may_guess(self, conn: HTTPConnection) -> bool:
        """Whether a guessable token may be compared for this request: only while the address has a place left for
        one more wrong token, which this request then holds until it is `released`, `failed` or `ended`; requests
        with one token share a place, and one already counted needs none. When not, the request's answer is settled
        too: should it fail, it is a 429, even if the address is let go in between (a right token not compared
        must never read as a revoked one)."""
        key = self._key(conn)
        if key is None:
            return True
        with self._lock:
            if conn.scope.get(ENDED_KEY):  # cancelled while its thread was on the way here: nothing would release it
                return False
            if key in self._worked:
                return True
            now, digest = self.clock(), self._digest(conn)
            wait = self._wait(key, now)
            if wait is None:
                found, held = self._failed.get(key), self._places.get(key, {})
                counted = found.tokens if found is not None else {}
                if digest in counted:
                    return True
                if digest in held or len(counted) + len(held.keys() - counted.keys()) < self.attempts:
                    held[digest] = held.get(digest, 0) + 1
                    self._places[key] = held
                    conn.scope.setdefault(PLACE_KEY, []).append((key, digest))
                    return True
                wait = BUSY_SECONDS
        conn.scope.setdefault(HELD_KEY, [])[:] = [wait]
        return False

    def released(self, conn: HTTPConnection) -> None:
        """The place this request holds, if any, is free again: its token was right."""
        with self._lock:
            self._release(conn)

    def ended(self, conn: HTTPConnection) -> None:
        """The request is over: it holds no place, and takes none after this, though a thread of its own may still be
        about to check its token."""
        with self._lock:
            conn.scope.setdefault(ENDED_KEY, []).append(True)
            self._release(conn)

    def hold(self, conn: HTTPConnection) -> bool:
        """Whether the address is limited now; if so, this request's failure will be a 429."""
        key = self._key(conn)
        if key is None:
            return False
        with self._lock:
            wait = self._wait(key, self.clock())
        cell = conn.scope.get(HELD_KEY)
        if wait is not None and isinstance(cell, list):
            cell[:] = [wait]
        return wait is not None

    def worked(self, conn: HTTPConnection) -> None:
        """A guessable token was right at this address."""
        key = self._key(conn)
        if key is None:
            return
        with self._lock:
            self._worked[key] = None
            self._worked.move_to_end(key)
            if len(self._worked) > WORKED_CAP:
                self._worked.popitem(last=False)

    def failed(self, conn: HTTPConnection, wrong: bool) -> int | None:
        """A request failed: the seconds to wait when it is to be answered 429, None for its own answer. `wrong`: a
        wrong token, which counts here; otherwise one muxtower made for something that has ended, which does not.
        While limited nothing is added, so an address is let go when it was told."""
        cell = conn.scope.get(HELD_KEY)
        if isinstance(cell, list) and cell:
            return int(cell[0])
        key = self._key(conn)
        if key is None:
            return None
        digest = self._digest(conn)
        with self._lock:
            self._release(conn)  # for the token counted in its place, under the same lock
            now = self.clock()
            if (wait := self._wait(key, now)) is not None:
                return wait
            tell = wrong and self._add(key, digest, now)
        if tell:
            logger.warning(
                "%s presented %d different wrong tokens within %d s: what fails there is answered 429 for now "
                "(docs/security.md)", key, self.attempts, int(self.window),
            )  # fmt: skip
        return None

    def _digest(self, conn: HTTPConnection) -> bytes:
        return hashlib.blake2b(presented(conn).encode(), key=self._salt, digest_size=8).digest()

    def _release(self, conn: HTTPConnection) -> None:
        """Under the lock."""
        cell = conn.scope.get(PLACE_KEY)
        while cell:
            key, digest = cell.pop()
            held = self._places[key]
            held[digest] -= 1
            if not held[digest]:
                del held[digest]
            if not held:
                del self._places[key]

    def _key(self, conn: HTTPConnection) -> str | None:
        """What the client is limited under; None: never limited."""
        client = self.addresses.identified(conn) if self.enabled else None
        return None if client is None else address_key(client)

    def _wait(self, key: str, now: float) -> int | None:
        """Under the lock."""
        found = self._failed.get(key)
        if found is None:
            return None
        while found.tokens and now - next(iter(found.tokens.values())) >= self.window:
            found.tokens.popitem(last=False)
        if len(found.tokens) < self.attempts:
            return None
        return int(self.window - (now - next(iter(found.tokens.values())))) + 1

    def _add(self, key: str, digest: bytes, now: float) -> bool:
        """Under the lock. True when the address became limited and that should be logged."""
        while self._failed and now - self._newest(next(iter(self._failed.values()))) >= self.window:
            self._failed.popitem(last=False)
        found = self._failed.setdefault(key, _Address())
        if digest in found.tokens:
            return False
        found.tokens[digest] = now
        self._failed.move_to_end(key)
        if len(self._failed) > ADDRESSES_CAP:
            self._failed.popitem(last=False)
        if len(found.tokens) < self.attempts:
            return False
        if found.told_at is not None and now - found.told_at < self.window:
            return False
        if self._logged_at is not None and now - self._logged_at < LOG_EVERY_SECONDS:
            return False
        found.told_at = self._logged_at = now
        return True

    def _newest(self, address: _Address) -> float:
        return next(reversed(address.tokens.values()), float("-inf"))
