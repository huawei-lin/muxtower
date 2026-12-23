"""Optional native plan reader for one machine's default profile.

The CLI owns its normal network access and credential lifecycle. No credential or project is opened
by the daemon. No path search, terminal, inherited provider tokens, or diagnostics in the report.
"""

import json
import logging
import os
import selectors
import signal
import subprocess
import time
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

from muxtower.subscriptions.antigravity import antigravity_windows
from muxtower.subscriptions.models import PlanReport, Provider
from muxtower.subscriptions.parse import account_key
from muxtower.subscriptions.sources import Keep

logger = logging.getLogger("muxtower.plan_usage")
MAX_BYTES = 256 * 1024
TIMEOUT_SECONDS = 45.0  # mostly 2 s, but it has been seen to take well over 15
KEEP_SECONDS = 3600.0  # reads that time out leave a reading standing this long (the app says how old it is)


@dataclass
class NativeUsage:
    binary: Path
    home: Path
    _failed: bool = field(init=False, default=False)
    _read_at: datetime | None = field(init=False, default=None)

    def __call__(self, now: datetime) -> PlanReport | None:
        standing = self._read_at is not None and now - self._read_at < timedelta(seconds=KEEP_SECONDS)
        try:
            try:
                output = _usage(self.binary, self.home)
            except (TimeoutError, subprocess.TimeoutExpired):
                # A slow reply says nothing about the sign-in, unlike every other failure.
                if standing:
                    logger.info("plan usage: native usage timed out; kept the last reading")
                    raise Keep() from None
                output = _usage(self.binary, self.home)  # nothing to show meanwhile: once more, now
            windows = antigravity_windows(json.loads(output.decode("utf-8")))
        except (TimeoutError, subprocess.TimeoutExpired):
            windows = []
        except (OSError, ValueError, OverflowError, RecursionError):
            windows = []
        if not windows:
            if not self._failed:
                logger.info("plan usage: native usage unavailable")
            self._failed = True
            self._read_at = None
            return None
        self._failed = False
        self._read_at = now
        provider = Provider.ANTIGRAVITY
        return PlanReport(
            provider=provider,
            account=account_key(provider, str(self.home)),
            windows=windows,
            observed_at=now,
        )


def _usage(binary: Path, home: Path) -> bytes:
    if not binary.is_absolute() or not home.is_absolute() or not binary.is_file():
        raise ValueError
    env = {"HOME": str(home), "PATH": "/usr/bin:/bin", "BROWSER": "/usr/bin/false", "CI": "1", "NO_COLOR": "1"}
    deadline = time.monotonic() + TIMEOUT_SECONDS
    with subprocess.Popen(  # noqa: S603 - local opt-in, absolute registered binary and fixed arguments
        [str(binary), "usage", "--json"],
        cwd="/",
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=True,
    ) as child:
        try:
            output, said = _read(child, deadline)
            if child.wait(timeout=max(0, deadline - time.monotonic())):
                # It gives up by itself after 20 s of waiting for its sign-in service ("timed out waiting for
                # authentication"); signed out, it says so at once ("Please sign in").
                raise TimeoutError if b"timed out" in said.lower() else ValueError
            return output
        finally:
            if child.returncode is None:
                with suppress(ProcessLookupError):
                    os.killpg(child.pid, signal.SIGKILL)


def _read(child: subprocess.Popen[bytes], deadline: float) -> tuple[bytes, bytes]:
    """Drain both pipes within one byte and time budget: stdout, stderr."""
    assert child.stdout and child.stderr
    output, said = bytearray(), bytearray()
    left = MAX_BYTES
    with selectors.DefaultSelector() as pipes:
        pipes.register(child.stdout, selectors.EVENT_READ)
        pipes.register(child.stderr, selectors.EVENT_READ)
        while pipes.get_map():
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not (ready := pipes.select(remaining)):
                raise TimeoutError
            for key, _ in ready:
                chunk = os.read(key.fd, min(left + 1, 8192))
                if not chunk:
                    pipes.unregister(key.fd)
                    continue
                left -= len(chunk)
                if left < 0:
                    raise ValueError
                (output if key.fileobj is child.stdout else said).extend(chunk)
    return bytes(output), bytes(said)
