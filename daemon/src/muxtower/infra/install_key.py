"""A key of this install's own: 32 random bytes, made on first use and kept as hex in a 0600 file in the state dir, as
the stream cookie's secret is. Missing, unreadable or not a key: a new one is made, and what was kept under the old
one simply never matches again (slash commands' candidates, messages typed and not proved sent). Never logged."""

import logging
import os
import secrets
import threading
from pathlib import Path

logger = logging.getLogger("muxtower.install_key")

KEY_BYTES = 32


class InstallKey:
    def __init__(self, path: Path, what: str) -> None:
        self.path = path
        self.what = what  # how the log calls it
        self._key: bytes | None = None
        self._lock = threading.Lock()

    def __call__(self) -> bytes:
        """Blocking (a file read, or a write the first time)."""
        with self._lock:
            if self._key is None:
                self._key = self._read() or self._make()
            return self._key

    def _read(self) -> bytes | None:
        try:
            key = bytes.fromhex(self.path.read_text().strip())
        except FileNotFoundError:
            return None
        except (OSError, ValueError):
            key = b""
        if len(key) != KEY_BYTES:  # unreadable, not hex, or not a key's length: all the same
            logger.warning("%s at %s is unreadable: making a new one", self.what, self.path)
            return None
        return key

    def _make(self) -> bytes:
        key = secrets.token_bytes(KEY_BYTES)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        part = self.path.with_name(f".{self.path.name}.{secrets.token_hex(4)}")
        fd = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(fd, "w") as out:
                out.write(key.hex())
            os.replace(part, self.path)  # whole or not there: never a half-written key
        except BaseException:
            part.unlink(missing_ok=True)  # no stray copy of a key that was never used
            raise
        return key
