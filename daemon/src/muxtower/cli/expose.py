"""`muxtower expose tailscale`: HTTPS in front of the daemon in one step.

`tailscale serve` puts the daemon at https://<machine>.<tailnet>.ts.net, with a certificate Tailscale
keeps, for the devices signed in to the same tailnet only (the phone runs the Tailscale app). Tailscale
keeps serving it across restarts. The address goes into the config as `public_url`, so pairing shows a QR
code and iPhones accept the daemon's notifications. `--off` undoes both."""

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from muxtower.cli.client import LocalDaemon
from muxtower.cli.config_file import Value, with_key, write_keys
from muxtower.cli.expose_lan import cmd_lan
from muxtower.cli.lan_view import CAVEAT, lan_status
from muxtower.config import config_path
from muxtower.lan import ALL_IPV4, http_url, lan_addresses, private_ip

# The Mac App Store app keeps its command line inside the app bundle, off PATH.
TAILSCALE_APPS = ("/Applications/Tailscale.app/Contents/MacOS/Tailscale",)


def find_tailscale() -> str | None:
    return shutil.which("tailscale") or next((p for p in TAILSCALE_APPS if os.access(p, os.X_OK)), None)


def _json(tailscale: str, *args: str) -> Any:
    try:
        out = subprocess.run(  # noqa: S603 - fixed argv
            [tailscale, *args, "--json"], capture_output=True, text=True, timeout=5, check=True
        ).stdout
        return json.loads(out or "{}")
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


def machine_name(tailscale: str) -> str | None:
    """This machine's name on the tailnet (box.tail1234.ts.net), when Tailscale is up here."""
    status = _json(tailscale, "status")
    if not isinstance(status, dict) or status.get("BackendState") not in (None, "Running"):
        return None
    return (status.get("Self") or {}).get("DNSName", "").rstrip(".") or None


TAILNET_SUFFIX = ".ts.net"


def is_tailnet_url(url: str | None) -> bool:
    """An address `muxtower expose tailscale` would set: https on a name under the tailnet's ts.net domain."""
    parts = urlsplit(url or "")
    return parts.scheme == "https" and (parts.hostname or "").endswith(TAILNET_SUFFIX)


def tailscale_url(port: int) -> str | None:
    """Where `tailscale serve` puts this daemon (its `port`) on the tailnet over https, as `muxtower expose
    tailscale` sets it up; None when Tailscale is not up here, or serves nothing or another daemon (a second one
    on this machine, say) at each of this machine's https ports."""
    tailscale = find_tailscale()
    name = machine_name(tailscale) if tailscale else None
    if tailscale is None or name is None:
        return None
    web = (_json(tailscale, "serve", "status") or {}).get("Web") or {}
    for host in web:
        served_name, _, listen = str(host).partition(":")
        if served_name != name or not (listen or "443").isdigit():
            continue
        https = int(listen or "443")
        if _proxies_to(served(tailscale, name, https), port):
            return f"https://{name}" + ("" if https == 443 else f":{https}")
    return None


def _proxies_to(target: str | None, port: int) -> bool:
    """A proxy target that is this machine's `port` (http://127.0.0.1:8731, localhost, or a bare port)."""
    if not target:
        return False
    if target.isdigit():
        return int(target) == port
    parts = urlsplit(target if "://" in target else f"http://{target}")
    try:
        return parts.port == port and parts.hostname in ("127.0.0.1", "localhost", "::1")
    except ValueError:
        return False


def served(tailscale: str, name: str, port: int) -> str | None:
    """What Tailscale serves at https://name:port/ already: a proxy's target, "" for anything else."""
    config = _json(tailscale, "serve", "status") or {}
    if str(port) in (config.get("TCP") or {}) and not config["TCP"][str(port)].get("HTTPS"):
        return ""  # forwarded as plain TCP
    root = ((config.get("Web") or {}).get(f"{name}:{port}") or {}).get("Handlers", {}).get("/")
    return None if root is None else str(root.get("Proxy") or "")


def with_public_url(text: str, url: str | None) -> str:
    """The config file's text with its top-level `public_url` set to `url` (None: removed)."""
    return with_key(text, "public_url", url)


def _write(file: Path, key: str, value: Value) -> bool:
    return write_keys(file, {key: value})


def cmd_expose(args: argparse.Namespace, daemon: LocalDaemon) -> int:
    if args.via is None:
        settings = daemon.settings
        print(f"Primary: {http_url(settings.host, settings.port)}")
        print("Fixed LAN listeners:", ", ".join(http_url(ip, settings.port) for ip in settings.extra_hosts) or "none")
        for line in lan_status(settings):
            print(line)
        print("Public URL:", settings.public_url or "not set")
        return 0
    if args.via == "lan":
        return _fixed(args, daemon) if args.ip or args.all else cmd_lan(args, daemon)
    tailscale = find_tailscale()
    if tailscale is None:
        print("Tailscale is not installed here: https://tailscale.com/download", file=sys.stderr)
        return 1
    name = machine_name(tailscale)
    if name is None:
        print("Tailscale is not signed in here: run `tailscale up` first", file=sys.stderr)
        return 1
    port = args.https_port
    url = f"https://{name}" + ("" if port == 443 else f":{port}")
    target = f"http://127.0.0.1:{daemon.settings.port}"
    file = config_path()
    now = served(tailscale, name, port)

    if args.off:
        if now == target:
            subprocess.run([tailscale, "serve", f"--https={port}", "off"], check=False)  # noqa: S603
        print(f"{url} no longer serves muxtower")
        return 0 if daemon.settings.public_url != url or _write(file, "public_url", None) else 1

    if now not in (None, target):
        print(
            f"Tailscale already serves something else at {url} ({now or 'TCP'}); "
            "pick another port with --https-port, e.g. 8443",
            file=sys.stderr,
        )
        return 1
    if now is None:
        # Not captured: the first time, Tailscale may print a link to turn HTTPS on for the tailnet and wait.
        done = subprocess.run([tailscale, "serve", "--bg", f"--https={port}", target], check=False)  # noqa: S603
        if done.returncode != 0:
            print(
                "\n`tailscale serve` failed. On Linux it needs root, or this user as Tailscale's operator: "
                "`sudo tailscale set --operator=$USER`, then run this again.",
                file=sys.stderr,
            )
            return 1
    print(f"serving {url} → {target} (only devices on your tailnet reach it)")

    if daemon.settings.public_url != url:
        if not _write(file, "public_url", url):
            return 1
        print(f"public_url = {url} written to {file}")
        if os.environ.get("MUXTOWER_PUBLIC_URL"):
            print("note: MUXTOWER_PUBLIC_URL is set and wins over the config file", file=sys.stderr)
        if daemon.running():
            print("The daemon is running: restart it so notifications to iPhones use this address.")
    print("Next: install Tailscale on your phone, sign in to the same tailnet, and run `muxtower pair`.")
    return 0


def _fixed(args: argparse.Namespace, daemon: LocalDaemon) -> int:
    """`--ip` and `--all`: a fixed listener (extra_hosts), bound only as the daemon starts."""
    settings = daemon.settings
    try:
        assigned = lan_addresses()
    except ValueError as exc:
        print(exc, file=sys.stderr)
        return 1
    if args.all:
        address = ALL_IPV4
    else:
        address = private_ip(args.ip) or ""
        if address not in assigned:
            print("Choose a private address on a LAN interface.", file=sys.stderr)
            return 1
    hosts: list[str] = []
    dropped: list[str] = []
    for stored in settings.extra_hosts:
        (hosts if stored == ALL_IPV4 or stored in assigned else dropped).append(stored)
    if address == ALL_IPV4:
        print("Warning: this exposes muxtower on every IPv4 interface, including public ones.")
    elif ALL_IPV4 in hosts:
        print(
            "Warning: muxtower still listens on every IPv4 interface. "
            "To narrow it, run `muxtower expose lan --off` first, then add the address."
        )
    if address not in hosts:
        hosts.append(address)
    if not _write(config_path(), "extra_hosts", hosts):
        return 1
    for old in dropped:
        print(f"Removed LAN address {old}: not on this machine now.")
    print(f"LAN: {http_url(address, settings.port)} (a fixed listener: `muxtower expose lan` follows the network)")
    print("Restart muxtower for the change to take effect.")
    print(CAVEAT)
    return 0


def add_expose_parser(sub: Any) -> None:
    expose = sub.add_parser("expose", help="show configured addresses or expose on LAN or Tailscale")
    expose.set_defaults(func=cmd_expose)
    targets = expose.add_subparsers(dest="via")
    lan = targets.add_parser("lan", help="serve muxtower on this machine's LAN (plain HTTP), following its networks")
    mode = lan.add_mutually_exclusive_group()
    mode.add_argument(
        "--approved", action="store_true", help="only networks you approve, approving the ones here now (the default)"
    )
    mode.add_argument(
        "--any-private", action="store_true", help="any private network this machine is on, cafés and hotels too"
    )
    mode.add_argument("--forget", action="store_true", help="stop approving the networks this machine is on now")
    mode.add_argument("--off", action="store_true", help="LAN off: forget approved networks, remove fixed listeners")
    mode.add_argument("--ip", help="advanced: a fixed listener on this private address (applied at restart)")
    mode.add_argument("--all", action="store_true", help="advanced: a fixed listener on every IPv4 interface")
    lan.add_argument(
        "--no-router-network", action="append", default=[], metavar="CIDR",
        help="approve this network without a router (e.g. 10.9.0.0/24): known only by its address range",
    )  # fmt: skip
    lan.add_argument("--name", help='the name devices open (default: this machine\'s .local name); "" to unset')
    tail = targets.add_parser("tailscale", help="HTTPS on your tailnet")
    tail.add_argument("--https-port", type=int, default=443, help="the port on the tailnet (default 443)")
    tail.add_argument("--off", action="store_true", help="stop serving it and remove public_url")
