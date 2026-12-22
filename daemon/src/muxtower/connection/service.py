"""How a request reached this daemon, and turning Tailscale Funnel off, the one public path the daemon can close.

Labels only: nothing outside `connection/` reads them, and turning off is decided from Tailscale's own state, read
again at that moment, never from a request's headers (`tests/test_connection_spoofing.py`)."""

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, replace

from muxtower.connection import words
from muxtower.connection.classify import Arrival, Seen, classify, listener_of
from muxtower.connection.models import (
    ConnectionPath,
    LanReach,
    PathKind,
    Reach,
    Tailnet,
    TailnetPort,
    TurnOff,
    TurnOffError,
    TurnOffState,
)
from muxtower.connection.ports import TailscalePort, TailscaleUnread
from muxtower.connection.serve_config import ServedPort, TailnetState, floor
from muxtower.errors import Conflict

logger = logging.getLogger("muxtower.connection")

FRESH_SECONDS = 60.0
ANSWER_FIRST_SECONDS = 0.5  # the 202 may travel over the path about to close
Read = tuple[TailnetState | None, ServedPort | None]  # what is served, and what of it can be closed
Record = Callable[[str, str, str | None], None]  # who, what, detail


@dataclass(frozen=True)
class Listening:
    """The daemon's own listeners, as configured, and whether LAN mode holds an address."""

    host: str
    port: int
    extra_hosts: list[str]
    lan: Callable[[str | None], bool]
    lan_reach: Callable[[], LanReach | None] = lambda: None  # LAN mode as set; None: off


class ConnectionService:
    def __init__(
        self, listening: Listening, tailscale: TailscalePort, record: Record,
        clock: Callable[[], float] = time.monotonic, wait: float = ANSWER_FIRST_SECONDS,
    ) -> None:  # fmt: skip
        self.listening = listening
        self.tailscale = tailscale
        self.record = record
        self.clock = clock
        self.wait = wait
        self._reading = threading.Lock()  # one read at a time
        self._read_at: float | None = None
        self._last: Read = (None, None)  # not known is kept as long as an answer
        self._said: str | None = None
        self._run = threading.Lock()  # held while a turn-off runs
        self._failed: TurnOffError | None = None
        self.running: threading.Thread | None = None

    # --- reading ---------------------------------------------------------------------------------------------

    def describe(self, arrival: Arrival, owner: bool) -> ConnectionPath:
        """Blocking. `owner`: a device's token, not the muxtower command's."""
        at = self.listening
        listener = listener_of(arrival.local, at.lan(arrival.local), at.host, at.extra_hosts)
        state, closable = self._tailnet()
        seen = _confirmed(classify(arrival, listener), state)
        funnel = [p.port for p in state.ports if p.funnel] if state else []
        reach = at.lan_reach()
        return ConnectionPath(
            kind=seen.kind, reach=seen.reach, reported=seen.reported, listener=listener, client=arrival.client,
            detail=words.detail(seen),
            steps=words.steps(seen, listener, at.host, funnel),
            funnel_steps=words.funnel_steps(funnel) if funnel else [],
            tailnet=_shown(state),
            funnel_url=state.url(closable.port) if owner and state and closable else None,
            turn_off=self._turn_off(off=state is not None and not funnel),
            lan=words.lan(reach) if reach else None,
        )  # fmt: skip

    def _tailnet(self, again: bool = False) -> Read:
        """At most FRESH_SECONDS old. While another request reads, the last answer as it is (none yet: not known), so
        that a slow `tailscale` holds one worker thread, never one per request. `again`: read now, waiting its turn."""
        if not again and self._fresh():
            return self._last
        if not self._reading.acquire(blocking=again):
            return self._last
        try:
            if again or not self._fresh():
                self._last = self._read()
                self._read_at = self.clock()
            return self._last
        finally:
            self._reading.release()

    def _fresh(self) -> bool:
        return self._read_at is not None and self.clock() - self._read_at < FRESH_SECONDS

    def _read(self) -> Read:
        try:
            state = self.tailscale.state(self.listening.port)
        except TailscaleUnread as exc:
            if str(exc) != self._said:  # once, until it changes
                logger.info("connection paths: %s", exc)
            self._said = str(exc)
            return None, None
        self._said = None
        return state, next((p for p in state.ports if p.funnel and self._can_close(p, state)), None)

    def _can_close(self, served: ServedPort, state: TailnetState) -> bool:
        """`tailscale serve` here would change nothing but Funnel: the port is ours alone, and both the command and
        tailscaled are new enough for its proxy text."""
        needed = floor(served.alone, self.listening.port) if served.alone else None
        if needed is None or state.daemon_version is None or state.daemon_version < needed:
            return False
        cli = self.tailscale.cli_version()
        return cli is not None and cli >= needed

    def _turn_off(self, off: bool) -> TurnOff:
        if self._run.locked():
            return TurnOff(state=TurnOffState.RUNNING)
        failed = self._failed
        if failed is None or off:  # off since, however it went off
            return TurnOff()
        return TurnOff(state=TurnOffState.FAILED, error=failed, message=words.ERRORS[failed])

    # --- turning Funnel off ----------------------------------------------------------------------------------

    def turn_funnel_off(self, url: str, who: str) -> None:
        """Blocking. Checks, then starts it: it runs once the answer had time to leave. `url` only says what the
        owner was looking at; the command is made from Tailscale's state alone."""
        if not self._run.acquire(blocking=False):
            raise Conflict("Funnel is already being turned off")
        try:
            state, closable = self._tailnet(again=True)
            if state is None or closable is None or closable.alone is None:
                raise Conflict("muxtower cannot turn this off safely: follow the steps instead")
            if url.rstrip("/").lower() != state.url(closable.port):
                raise Conflict("that is not the public address any more: look again")
            self._failed = None
            self.record(who, "funnel-off asked", f"port {closable.port}")
            self.running = threading.Thread(
                target=self._close, args=(closable.port, closable.alone, who), name="funnel-off", daemon=True
            )
            self.running.start()
        except BaseException:
            self._run.release()
            raise

    def _close(self, port: int, proxy: str, who: str) -> None:
        failed: TurnOffError | None = TurnOffError.UNCONFIRMED
        try:  # whatever stops it (a SystemExit too), the run ends
            try:
                time.sleep(self.wait)
                said = self.tailscale.serve(port, proxy)
                state, _ = self._tailnet(again=True)  # the only thing that says "off"
                if state is not None:
                    still = any(p.port == port and p.funnel for p in state.ports)
                    failed = (said or TurnOffError.STILL_ON) if still else None
            except Exception as exc:  # noqa: BLE001 - its text or its traceback could name the tailnet
                logger.error("turning Funnel off stopped: %s", type(exc).__name__)
            try:
                self.record(who, f"funnel-off {'failed' if failed else 'done'}",
                            f"port {port}" + (f": {failed}" if failed else ""))  # fmt: skip
            except Exception as exc:  # noqa: BLE001 - an audit that fails does not undo the run
                logger.error("turning Funnel off was not recorded: %s", type(exc).__name__)
        finally:
            self._failed = failed
            self._run.release()


def _confirmed(seen: Seen, state: TailnetState | None) -> Seen:
    """A Tailscale header with Tailscale's own word on Funnel: only ever more public."""
    if seen.kind in (PathKind.TAILSCALE, PathKind.FUNNEL) and state and any(p.funnel for p in state.ports):
        return replace(seen, reach=Reach.PUBLIC, reported=False)
    return seen


def _shown(state: TailnetState | None) -> Tailnet | None:
    if state is None:
        return None
    ports = [TailnetPort(port=p.port, funnel=p.funnel) for p in state.ports]
    return Tailnet(name=state.name, addresses=list(state.addresses), ports=ports)
