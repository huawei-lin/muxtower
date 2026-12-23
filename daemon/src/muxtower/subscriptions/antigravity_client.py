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
TIMEOUT_SECONDS = 30.0  # mostly 2 s, seen up to 23; it gives up by itself at 20, or hangs saying nothing
KEEP_SECONDS = 3600.0  # reads that fail leave a reading standing this long (the app says how old it is)
RETRY_SECONDS = 75.0  # with nothing read yet, it is asked again until this long has passed
RETRY_PAUSE = 5.0
EXIT_SECONDS = 2.0  # it can hang after its whole answer: what it is given to end by itself


class Unanswered(Exception):
    """It said nothing about the plan, nor that it is signed out: its service was slow or out of reach."""


@dataclass
class NativeUsage:
    binary: Path
    home: Path
    _failed: bool = field(init=False, default=False)
    _read_at: datetime | None = field(init=False, default=None)

    def __call__(self, now: datetime) -> PlanReport | None:
        standing = self._read_at is not None and now - self._read_at < timedelta(seconds=KEEP_SECONDS)
        try:
            windows = antigravity_windows(json.loads(self._answer(once=standing or self._failed).decode("utf-8")))
        except Unanswered:
            if standing:
                logger.info("plan usage: native usage did not answer; kept the last reading")
                raise Keep() from None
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

    def _answer(self, once: bool) -> bytes:
        until = time.monotonic() + RETRY_SECONDS
        while True:
            try:
                return _usage(self.binary, self.home)
            except Unanswered:
                if once or time.monotonic() >= until:
                    raise
            time.sleep(RETRY_PAUSE)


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
            output, said, ended = _read(child, deadline)
            if ended and child.wait(timeout=max(0, deadline - time.monotonic())):
                # Signed out, it says so at once: "Please sign in to view account usage". Anything else is its
                # service ("timed out waiting for authentication", "… quota summary: context deadline exceeded").
                raise ValueError if b"sign in" in said.lower() else Unanswered
            return output
        except (TimeoutError, subprocess.TimeoutExpired):
            raise Unanswered from None
        finally:
            if child.returncode is None:
                with suppress(ProcessLookupError):
                    os.killpg(child.pid, signal.SIGKILL)


def _read(child: subprocess.Popen[bytes], deadline: float) -> tuple[bytes, bytes, bool]:
    """Drain both pipes within one byte and time budget: stdout, stderr, and whether both ended. Once stdout is a whole
    answer they get only `EXIT_SECONDS` more to."""
    assert child.stdout and child.stderr
    output, said = bytearray(), bytearray()
    left, whole = MAX_BYTES, False
    with selectors.DefaultSelector() as pipes:
        pipes.register(child.stdout, selectors.EVENT_READ)
        pipes.register(child.stderr, selectors.EVENT_READ)
        while pipes.get_map():
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not (ready := pipes.select(remaining)):
                if whole:
                    return bytes(output), bytes(said), False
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
                if not whole and key.fileobj is child.stdout and _whole(output):
                    whole = True
                    deadline = min(deadline, time.monotonic() + EXIT_SECONDS)
    return bytes(output), bytes(said), True


def _whole(output: bytearray) -> bool:
    if not output.rstrip().endswith(b"}"):
        return False
    try:
        return isinstance(json.loads(output), dict)
    except (ValueError, RecursionError):
        return False
