"""One-time pairing codes. A code is shown (QR or text) to a new device, which redeems it once for its
own device token. Codes are stored hashed, expire quickly, and claims are rate limited per client."""

import hashlib
import secrets
import time
from collections import defaultdict, deque
from datetime import UTC, datetime, timedelta

from muxtower.auth.models import ClaimResult, PairCode
from muxtower.auth.service import TokenService
from muxtower.config import PairingMode, PairingSettings
from muxtower.errors import Invalid, TooManyRequests, Unauthorized
from muxtower.infra.db import Database
from muxtower.security.models import FailureKind, NotAGuess

ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no 0/O, 1/I
CLAIMS_PER_MINUTE = 10


def normalize(code: str) -> str:
    return "".join(c for c in code.upper() if c in ALPHABET)


def new_code() -> str:
    """A code as a device types it: eight letters and digits, shown in two fours."""
    raw = "".join(secrets.choice(ALPHABET) for _ in range(8))
    return f"{raw[:4]}-{raw[4:]}"


def _hash(code: str) -> str:
    return hashlib.sha256(normalize(code).encode()).hexdigest()


class PairingService:
    def __init__(self, db: Database, tokens: TokenService, settings: PairingSettings, daemon_name: str) -> None:
        self.db = db
        self.tokens = tokens
        self.settings = settings
        self.daemon_name = daemon_name
        self._attempts: dict[str, deque[float]] = defaultdict(deque)

    def create_code(self, created_by: str, code: str | None = None) -> PairCode:
        """A code that works from now: a new one, or `code`, shown before it worked (`auth/confirm.py`)."""
        shown = code or new_code()
        raw = normalize(shown)
        expires = datetime.now(UTC) + timedelta(seconds=self.settings.code_ttl_seconds)
        with self.db.connect() as conn:
            conn.execute("DELETE FROM pair_codes WHERE expires_at < ?", (datetime.now(UTC).isoformat(),))
            conn.execute(
                "INSERT INTO pair_codes (code_hash, created_by, expires_at) VALUES (?, ?, ?)",
                (_hash(raw), created_by, expires.isoformat()),
            )
        return PairCode(code=f"{raw[:4]}-{raw[4:]}", expires_at=expires)

    def _rate_limit(self, client: str) -> None:
        window = self._attempts[client]
        now = time.monotonic()
        while window and now - window[0] > 60:
            window.popleft()
        if len(window) >= CLAIMS_PER_MINUTE:
            raise TooManyRequests("too many pairing attempts; wait a minute")
        window.append(now)

    def redeem(self, code: str, client: str) -> str:
        """Uses the code up, for whatever joins with it (a device here, or a node: `nodes/hub.py`): who made it."""
        self._rate_limit(client)
        now = datetime.now(UTC).isoformat()
        with self.db.connect() as conn:
            # Single statement: two devices racing for one code cannot both win.
            used = conn.execute(
                """UPDATE pair_codes SET used_at = ?
                   WHERE code_hash = ? AND used_at IS NULL AND expires_at > ?""",
                (now, _hash(code), now),
            ).rowcount
            made = conn.execute("SELECT created_by FROM pair_codes WHERE code_hash = ?", (_hash(code),)).fetchone()
        if not used:
            kind = FailureKind.PAIR_CODE if normalize(code) else NotAGuess.NO_CREDENTIAL
            raise Unauthorized("pairing code is wrong, used, or expired", kind)
        return str(made[0]) if made else ""

    def claim(self, code: str, device_name: str, client: str) -> tuple[ClaimResult, str]:
        """The device's token, and who made the code it redeemed (a device's name, or the command's)."""
        made_by = self.redeem(code, client)
        if self.settings.mode == PairingMode.SHARED:
            if not self.settings.shared_token:
                raise Invalid("pairing.mode is 'shared' but pairing.shared_token is not set")
            shared = ClaimResult(token=self.settings.shared_token, device_name="shared", daemon_name=self.daemon_name)
            return shared, made_by
        device, token = self.tokens.create(self.tokens.unique_name(device_name.strip()))
        return ClaimResult(token=token, device_name=device.name, daemon_name=self.daemon_name), made_by
