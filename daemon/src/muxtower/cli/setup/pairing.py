"""Step 4: pair a phone: `muxtower pair` itself (its QR code, its confirmation when a device was paired before),
then waiting until the scan pairs a device. Only a device paired after the code was made counts, so one paired
another way meanwhile is not taken for this scan."""

import argparse
from datetime import UTC, datetime

from muxtower.cli.client import DaemonError
from muxtower.cli.pair import cmd_pair
from muxtower.cli.setup.steps import Context, Option, Outcome, Step, clean

POLL_SECONDS = 2.0


def _devices(ctx: Context) -> list[dict[str, str]] | None:
    try:
        found = ctx.daemon.request("GET", "/v1/devices")
    except DaemonError:
        return None
    return found if isinstance(found, list) else None


def _hub(ctx: Context) -> str | None:
    try:
        hub = ctx.daemon.request("GET", "/v1/hub")
    except DaemonError:
        return None
    return clean(hub["url"]) if isinstance(hub, dict) and hub.get("url") else None


def current(ctx: Context) -> str:
    if not ctx.daemon.running():
        return "the daemon is not running (pairing starts it)"
    devices = _devices(ctx)
    if devices is None:
        return "the daemon did not say which devices are paired"
    hub = _hub(ctx)
    said = f"{len(devices)} device{'s' if len(devices) != 1 else ''} paired"
    return f"{said}; this machine reports to the hub {hub}" if hub else said


def options(ctx: Context) -> list[Option]:
    pair = Option("pair", "Show the QR code", "scan it with the phone's camera; the code works once, 5 minutes")
    later = Option("later", "Not now", "`muxtower pair` any time")
    if ctx.daemon.running():
        if hub := _hub(ctx):
            return [Option("later", "Not now", f"pair phones on the hub {hub}: they reach this machine there"), pair]
        if _devices(ctx):
            return [later, pair]
    return [pair, later]


def _created(device: dict[str, str]) -> datetime | None:
    try:
        created = datetime.fromisoformat(str(device.get("created_at")))
    except ValueError:
        return None
    return created if created.tzinfo else created.replace(tzinfo=UTC)


def wait_for_scan(ctx: Context, since: datetime, before: set[str]) -> Outcome:
    seconds = ctx.settings.pairing.code_ttl_seconds
    ctx.say("", "Waiting for the phone to scan the code (Ctrl-C stops waiting)…")
    end = ctx.clock() + seconds
    try:
        while ctx.clock() < end:
            for device in _devices(ctx) or []:
                created = _created(device)
                if created is not None and created >= since and device.get("name") not in before:
                    return Outcome(True, [f"Paired: {clean(device.get('name', ''))}"])
            ctx.sleep(POLL_SECONDS)
    except KeyboardInterrupt:
        return Outcome(True, ["Stopped waiting; the code still works until it expires."])
    return Outcome(False, ["No device paired before the code expired: `muxtower pair` makes a new one."])


def apply(ctx: Context, option: Option) -> Outcome:
    if option.key != "pair":
        return Outcome(True)
    try:
        ctx.daemon.ensure_running()
    except DaemonError as exc:
        return Outcome(False, [f"The daemon is not running: {exc}"])
    before = {str(d.get("name")) for d in _devices(ctx) or []}
    since = ctx.now().replace(microsecond=0)  # a time kept to the second still counts
    args = argparse.Namespace(url=None, app=None, revoke=None, join=None, code=None, leave=False, lan=False)
    try:
        if cmd_pair(args, ctx.daemon) != 0:
            return Outcome(False, ["No pairing code: see above."])
    except DaemonError as exc:
        return Outcome(False, [f"No pairing code: {exc}"])
    return wait_for_scan(ctx, since, before)


PAIR = Step("pair", "Pair a phone", "Pair a phone now?", current, options, apply)
