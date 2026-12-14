"""The pairing latch: once a device was ever paired here, what the `muxtower` command asks that pairs, joins, leaves or
revokes waits for the owner's confirmation on a device (`auth/confirm.py`). Before that (a fresh install) there is
no device to confirm with, so the command acts at once, and the first device paired is told so, once.

The latch is a file in the state folder (`pairing-latch`, 0600), read when the daemon starts and never through the
API: revoking every device does not open it again. Locked out (every device revoked or lost)? Stop the daemon,
delete the file, start it, then `muxtower pair`. Anyone with a shell as the owner's user can do that, an agent too:
it is no boundary against one (docs/security.md), only out of the token's and the API's reach, and loud: a daemon
that starts without the file though a device was paired before logs it, and tells the next device paired."""

import logging
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

logger = logging.getLogger("muxtower")

LATCH_FILE = "pairing-latch"


def locked_out(path: Path) -> str:
    """What the command is told when no device can confirm (every one revoked or lost)."""
    return (
        "no paired device can confirm this. If you lost them all: stop the daemon, delete "
        f"{path}, start it again, then run `muxtower pair` (docs/security.md)"
    )


class PairingLatch:
    def __init__(self, path: Path, devices: Callable[[], int], paired_before: Callable[[], bool]) -> None:
        self.path = path
        self.closed = path.exists()  # read here only: deleting it counts from the next start
        self.reopened_at: datetime | None = None  # it was gone at start, though a device was paired before
        if self.closed:
            return
        if devices():  # an install from before the latch, with devices: it is closed for them
            self.close()
        elif paired_before():
            self.reopened_at = datetime.now(UTC)
            logger.warning(
                "the pairing latch %s is gone though a device was paired here before: the muxtower command pairs "
                "the next device without a confirmation (as after deleting it to recover). If you did not delete it, "
                "check who did: anyone with a shell as this user can.",
                path,
            )

    def close(self) -> None:
        if self.closed:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            "A device was paired here: the muxtower command's pairing waits for a device's confirmation.\n"
            "Delete this file only to pair again with every device lost (docs/security.md).\n"
        )
        self.path.chmod(0o600)
        self.closed = True

    def first_pairing(self, device: str, at: datetime) -> str:
        """The once-only word to the first device paired without a confirmation (the latch was open)."""
        why = "no device was paired here yet"
        if self.reopened_at is not None:
            why = f"its latch ({self.path}) was gone, though devices had been paired here before"
        return (
            f"{device} was paired at {at:%Y-%m-%d %H:%M} UTC without a confirmation: {why}. Only the muxtower "
            "command on this machine could make its code. If that was not you, revoke it (Settings › Devices)."
        )
