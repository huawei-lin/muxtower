"""`muxtower pair`: show a one-time pairing code.

The daemon cannot know which address a device will reach it at (container, LAN, tailnet, proxy,
tunnel). With --url or `public_url` it shows a QR code for that address; otherwise it shows just the
code and the addresses it can see, and the device enters the code on whichever address it opened."""

import argparse
import shutil
import socket
import sys
import time
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote

import segno

from muxtower.cli.client import Daemon, LocalDaemon
from muxtower.cli.expose import tailscale_url
from muxtower.cli.lan_view import CAVEAT, NO_NAME, LanView, lan_view
from muxtower.config import Settings
from muxtower.infra.requirements import tmux_missing
from muxtower.lan import ALL_IPV4, http_url, lan_addresses, menu_addresses
from muxtower.lan.commands import ScanError
from muxtower.lan.config import ConfigUnreadable
from muxtower.lan.router import Unknown, couldnt_read, next_step


def _lan_ip() -> str | None:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("192.0.2.1", 9))  # TEST-NET address: picks the outbound interface, sends nothing
            ip: str = s.getsockname()[0]
        except OSError:
            return None
    return None if ip.startswith("127.") else ip


LOOPBACK = ("127.0.0.1", "localhost", "::1")


def candidates(
    port: int, host: str = "127.0.0.1", tailscale: str | None = None, lan: str | None = None
) -> list[tuple[str, str]]:
    """The addresses a device might reach this daemon at, each with what it is good for."""
    found = []
    if tailscale:
        found.append((tailscale, "Tailscale (https): works from any app, a hosted one too"))
    if lan:
        if host in LOOPBACK:
            found.append(
                (
                    f"http://{lan}:{port}",
                    "not reachable: the daemon listens on this machine only (run `muxtower expose lan`)",
                )
            )
        else:
            found.append((
                f"http://{lan}:{port}",
                "LAN, plain HTTP: open it directly in a browser; a hosted https app (such as app.muxtower.dev) "
                "cannot pair with plain HTTP, and there are no push notifications",
            ))  # fmt: skip
    found.append((f"http://127.0.0.1:{port}", "this machine only"))
    return found


POLL_SECONDS = 2.0


def asked(answer: Any) -> bool:
    """The daemon's 202: what the command asked waits for a device's confirmation (`auth/confirm.py`)."""
    return isinstance(answer, dict) and answer.get("state") == "pending" and "action" in answer


def confirmed(daemon: Daemon, answer: Any, sleep: Any = time.sleep) -> bool:
    """Waits for the owner's answer on a device, saying so; True once allowed and done. A device was paired here,
    so what the command asks that pairs, joins, leaves or revokes needs one (an agent can read its token)."""
    if not asked(answer):
        return True
    print("Open Todo on a paired device or tap the notification to allow or deny this request.", file=sys.stderr)
    if answer.get("code"):
        print(f"It shows the code {answer['code']}: allow it only if it matches.", file=sys.stderr)
    print(f"Waiting until {answer['expires_at'][11:19]} UTC (Ctrl-C stops waiting)…", file=sys.stderr)
    state = answer
    while state["state"] == "pending":
        sleep(POLL_SECONDS)
        state = daemon.request("GET", f"/v1/confirmations/{quote(state['id'])}")
    if state["state"] == "allowed":
        return True
    said = {"denied": "denied on a device", "expired": "no device answered in time", "failed": "allowed, but it failed"}
    error = f": {state['error']}" if state.get("error") else ""
    print(f"not done: {said.get(state['state'], state['state'])}{error}", file=sys.stderr)
    return False


def cmd_join(args: argparse.Namespace, daemon: LocalDaemon) -> int:
    """This daemon reports to a hub: its sessions are listed and driven there too."""
    if args.leave:
        if not confirmed(daemon, daemon.request("DELETE", "/v1/hub")):
            return 1
        print("left the hub; remove this node there too (Settings › Machines) to drop its sessions")
        return 0
    code = args.code or input("pairing code from the hub: ").strip()
    status = daemon.request("POST", "/v1/hub", {"url": args.join, "code": code})
    if asked(status):
        if not confirmed(daemon, status):
            return 1
        status = daemon.request("GET", "/v1/hub")
    print(f"joined {status['url']} as {status['name']}")
    if not status["connected"]:
        print("linking… `muxtower` shows whether it is connected")
    return 0


def _qr(url: str, app: str, code: str) -> None:
    link = f"{app}/pair#u={quote(url, safe='')}&c={code}"
    segno.make(link, error="L").terminal(compact=True)
    print(f"\nScan with the device's camera, or open {link}")
    print(f"Or open {url} on the device and enter the code: {code}")


def _lan(settings: Settings) -> LanView | None:
    """LAN mode as it stands here, when it is on; None when off or unreadable (said)."""
    try:
        view = lan_view(settings)
    except (ConfigUnreadable, ScanError) as exc:
        print(f"LAN mode: {exc}", file=sys.stderr)
        return None
    return view if view.config.mode is not None else None


def _lan_off_here(view: LanView) -> list[str]:
    said = [f"note: {note}" for note in view.plan.notes]
    networks = {f"{p.network.subnet} via {p.network.gateway or 'none'}" for p in view.plan.unapproved}
    said += [f"LAN is off here: {n} is not approved. `muxtower expose lan` approves it." for n in sorted(networks)]
    for place in view.plan.unidentified:
        why, gateway = place.why or Unknown.NO_ENTRY, place.network.gateway
        at = f"{place.network.subnet} via {gateway}"
        said.append(f"LAN is off here, on {at}: {couldnt_read(why)}. {next_step(why, gateway)}")
    return said


def cmd_pair(args: argparse.Namespace, daemon: LocalDaemon) -> int:
    daemon.ensure_running()
    if missing := tmux_missing(shutil.which("tmux") is not None):
        print(f"warning: {missing}", file=sys.stderr)
    if args.join or args.leave:
        return cmd_join(args, daemon)
    if args.revoke:
        if not confirmed(daemon, daemon.request("DELETE", f"/v1/devices/{quote(args.revoke)}")):
            return 1
        print(f"revoked {args.revoke!r}")
        return 0

    code = daemon.request("POST", "/v1/pair/codes")
    if asked(code):
        if not confirmed(daemon, code):
            return 1
        ttl = daemon.settings.pairing.code_ttl_seconds  # it works from when it was allowed
        code = {"code": code["code"], "expires_at": datetime.fromtimestamp(time.time() + ttl, UTC).isoformat()}
    expires = code["expires_at"][11:19]
    url = (args.url or daemon.settings.public_url or "").rstrip("/")
    extras = daemon.settings.extra_hosts
    view = _lan(daemon.settings)
    lan = view.base if view else None
    if args.lan and not lan:
        print("LAN mode serves no address here now: `muxtower expose lan` sets it up.", file=sys.stderr)
    if lan and (args.lan or not url):
        _qr(lan, (args.app or lan).rstrip("/"), code["code"])
        ip_urls = view.ip_urls() if view else []
        if view and view.name_url and ip_urls:
            print(f"Doesn't open on the device? {ip_urls[0]} (a pairing with it breaks when the address changes)")
        elif view and not view.name_url:
            print(NO_NAME)
        print(CAVEAT)
    elif url:
        _qr(url, (args.app or url).rstrip("/"), code["code"])
        if not url.startswith("https://") and "127.0.0.1" not in url:
            print("\nwarning: without HTTPS the app cannot install or receive notifications.", file=sys.stderr)
        if lan:
            print(f"LAN (plain HTTP): {lan}; `muxtower pair --lan` shows its QR code")
    else:
        # Which address a device will use (LAN, tailnet, a proxy, a tunnel) is not knowable from here, so
        # nothing is baked into a QR code. The device opens whatever address works for it.
        print(f"Pairing code: {code['code']}\n")
        tailscale = tailscale_url(daemon.settings.port)  # only where it reaches this daemon
        if not tailscale:
            print("No https address yet: `muxtower expose tailscale` gives it one (any app, push notifications).\n")
        print("Open this daemon's address on the new device and enter the code. Addresses seen from here:")
        for candidate, note in candidates(
            daemon.settings.port, daemon.settings.host, tailscale, None if extras or view else _lan_ip()
        ):
            print(f"  {candidate}  ({note})")
        print("\nFor a QR code, pass --url, set public_url in the config, or run `muxtower expose tailscale`.")
    if view and not view.plan.open:
        for line in _lan_off_here(view):
            print(line)
    if extras:
        try:
            available = lan_addresses()
        except ValueError as exc:
            print(exc, file=sys.stderr)
        else:
            suggested = menu_addresses(available)
            for ip in available:
                if ALL_IPV4 in extras and ":" not in ip:
                    show = ip in suggested
                else:
                    show = ip in extras
                if show:
                    print(f"LAN: {http_url(ip, daemon.settings.port)} (after a restart, if you just added it)")
        print(CAVEAT)
    print(f"The code works once and expires at {expires} UTC.")
    return 0
