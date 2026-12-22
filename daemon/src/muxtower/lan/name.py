"""This machine's mDNS name (build-box.local), which stays the same when the network or the address changes: the
name a pairing over the LAN uses, so it survives a network switch.

macOS: `scutil --get LocalHostName` (mDNSResponder always announces it, a renamed one after a conflict too).
Linux: avahi's own answer over the system bus (`busctl`, which comes with systemd), else systemd-resolved
when its mDNS responds on a link (the short host name). Neither: no name; `lan_name` in the config sets one.
Never checked by resolving it here: Linux resolves .local only with nss-mdns, so a failed lookup proves nothing.
Blocking: callers run it in a thread."""

import re
import socket
import sys

from muxtower.lan.commands import Run, ScanError, run_command
from muxtower.lan.config import host_name

AVAHI = [
    "busctl", "call", "--system", "org.freedesktop.Avahi", "/", "org.freedesktop.Avahi.Server", "GetHostNameFqdn",
]  # fmt: skip
_BUSCTL_STRING = re.compile(r'^s "(.+)"$')
_RESOLVED_LINK = re.compile(r"^Link \d+ \(([^)]+)\):\s*(\S+)$")


def _local(name: str | None) -> str | None:
    found = host_name(name)
    return found if found and found.endswith(".local") else None


def avahi_name(output: str) -> str | None:
    match = _BUSCTL_STRING.match(output.strip())
    return _local(match.group(1)) if match else None


def resolved_responds(output: str) -> bool:
    """`resolvectl mdns`: "Link 2 (eth0): yes" for a link where it announces this machine (not "resolve")."""
    return any((m := _RESOLVED_LINK.match(line.strip())) and m.group(2) == "yes" for line in output.splitlines())


def _output(run: Run, argv: list[str]) -> str | None:
    try:
        return run(argv)
    except ScanError:
        return None  # not there (no avahi, no system bus, no systemd-resolved): the next way, or no name


def local_name(platform: str | None = None, run: Run = run_command, hostname: str | None = None) -> str | None:
    if (platform or sys.platform) == "darwin":
        output = _output(run, ["/usr/sbin/scutil", "--get", "LocalHostName"])
        return _local(output.strip() + ".local") if output else None
    if (output := _output(run, AVAHI)) is not None:
        return avahi_name(output)
    if (output := _output(run, ["resolvectl", "mdns"])) is not None and resolved_responds(output):
        short = (hostname or socket.gethostname()).split(".")[0]
        return _local(f"{short}.local")
    return None
