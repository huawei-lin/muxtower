"""The `tailscale` command, with fixed argument lists and no shell. Nothing it prints is logged or passed on: it
names this machine's tailnet."""

import json
import subprocess
from typing import Any

from muxtower.connection.models import TurnOffError
from muxtower.connection.ports import TailscaleUnread
from muxtower.connection.serve_config import TailnetState, UnknownShape, Version, parse, version_of
from muxtower.infra.tailscale import find_tailscale

READ_SECONDS = 3.0
SERVE_SECONDS = 10.0


class TailscaleCli:
    def state(self, port: int) -> TailnetState:
        status = self._json("status", "--json", "--peers=false")
        if not isinstance(status, dict) or status.get("BackendState") != "Running":
            raise TailscaleUnread("Tailscale is not running")
        try:
            return parse(status, self._json("serve", "status", "--json"), port)
        except UnknownShape:
            raise TailscaleUnread("Tailscale answered in a form muxtower does not know") from None

    def cli_version(self) -> Version | None:
        try:
            return version_of(self._read("version"))
        except TailscaleUnread:
            return None

    def serve(self, https: int, proxy: str) -> TurnOffError | None:
        tailscale = find_tailscale()
        if tailscale is None:
            return TurnOffError.NOT_RUNNING
        try:  # on a timeout, run() kills the one process it started
            done = subprocess.run(  # noqa: S603 - fixed argv
                [tailscale, "serve", "--bg", f"--https={https}", proxy],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
                errors="replace", timeout=SERVE_SECONDS, check=False,
            )  # fmt: skip
        except subprocess.TimeoutExpired:
            return TurnOffError.TIMED_OUT
        except OSError:
            return TurnOffError.NOT_RUNNING
        return None if done.returncode == 0 else _why(done.stderr)

    def _json(self, *args: str) -> Any:
        try:
            return json.loads(self._read(*args) or "null")
        except ValueError:
            raise TailscaleUnread("Tailscale answered in a form muxtower does not know") from None

    def _read(self, *args: str) -> str:
        tailscale = find_tailscale()
        if tailscale is None:
            raise TailscaleUnread("Tailscale is not installed")
        try:
            return subprocess.run(  # noqa: S603 - fixed argv
                [tailscale, *args], stdin=subprocess.DEVNULL, capture_output=True, text=True, errors="replace",
                timeout=READ_SECONDS, check=True,
            ).stdout  # fmt: skip
        except subprocess.TimeoutExpired:
            raise TailscaleUnread("Tailscale did not answer in time") from None
        except (OSError, subprocess.SubprocessError):
            raise TailscaleUnread("Tailscale could not be read") from None


def _why(stderr: str) -> TurnOffError:
    said = stderr.lower()
    if any(words in said for words in ("access denied", "permission denied", "--operator", "sudo")):
        return TurnOffError.NEEDS_OPERATOR
    if any(words in said for words in ("failed to connect", "not running", "is tailscaled running")):
        return TurnOffError.NOT_RUNNING
    return TurnOffError.STILL_ON
