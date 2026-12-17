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
from datetime import datetime
from pathlib import Path

from muxtower.subscriptions.antigravity import antigravity_windows
from muxtower.subscriptions.models import PlanReport, Provider
from muxtower.subscriptions.parse import account_key

logger = logging.getLogger("muxtower.plan_usage")
MAX_BYTES = 256 * 1024
TIMEOUT_SECONDS = 15.0


@dataclass
class NativeUsage:
    binary: Path
    home: Path
    _failed: bool = field(init=False, default=False)

    def __call__(self, now: datetime) -> PlanReport | None:
        try:
            output = _usage(self.binary, self.home)
            windows = antigravity_windows(json.loads(output.decode("utf-8")))
        except (OSError, ValueError, OverflowError, RecursionError, subprocess.TimeoutExpired):
            windows = []
        if not windows:
            if not self._failed:
                logger.info("plan usage: native usage unavailable")
            self._failed = True
            return None
        self._failed = False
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
            output = _read(child, deadline)
            if child.wait(timeout=max(0, deadline - time.monotonic())):
                raise ValueError
            return output
        finally:
            if child.returncode is None:
                with suppress(ProcessLookupError):
                    os.killpg(child.pid, signal.SIGKILL)


def _read(child: subprocess.Popen[bytes], deadline: float) -> bytes:
    """Drain both pipes within one byte and time budget, retaining only stdout."""
    assert child.stdout and child.stderr
    output = bytearray()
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
                if key.fileobj is child.stdout:
                    output.extend(chunk)
    return bytes(output)
