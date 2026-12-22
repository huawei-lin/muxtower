"""This machine's `tailscale` command: where it is, and whether something it serves is a port of ours."""

import os
import shutil
from urllib.parse import urlsplit

# The Mac App Store app keeps its command line inside the app bundle, off PATH.
TAILSCALE_APPS = ("/Applications/Tailscale.app/Contents/MacOS/Tailscale",)


def find_tailscale() -> str | None:
    return shutil.which("tailscale") or next((p for p in TAILSCALE_APPS if os.access(p, os.X_OK)), None)


def proxies_to(target: str | None, port: int) -> bool:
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
