"""What this machine needs to run sessions and may lack: tmux. Said up front (`muxtower serve`, `pair`) and when a
session fails to start, with the command that installs it here."""

import shutil
import sys
from collections.abc import Callable

Which = Callable[[str], str | None]

# How to install tmux, first match wins: (platforms, a package manager found on the PATH, the command). The last
# rows need no manager. One table, so a new way (a Homebrew tap's formula) is a row.
INSTALL_HINTS: list[tuple[frozenset[str], str | None, str]] = [
    (frozenset({"darwin"}), "brew", "brew install tmux"),
    (frozenset({"linux"}), "apt-get", "sudo apt install tmux"),
    (frozenset({"linux"}), "dnf", "sudo dnf install tmux"),
    (frozenset({"linux"}), "pacman", "sudo pacman -S tmux"),
    (frozenset({"linux"}), "apk", "sudo apk add tmux"),
    (frozenset({"linux"}), "zypper", "sudo zypper install tmux"),
    # Homebrew on Linux, where muxtower's tap formula installs it (docs/release.md); after the system's own managers
    (frozenset({"linux"}), "brew", "brew install tmux"),
    (frozenset({"darwin"}), None, "install Homebrew (https://brew.sh), then brew install tmux"),
    (frozenset(), None, "install tmux with your system's package manager"),
]


def install_hint(platform: str = sys.platform, which: Which = shutil.which) -> str:
    """The command that installs tmux on this machine, as `INSTALL_HINTS` picks it."""
    for platforms, manager, command in INSTALL_HINTS:
        if (not platforms or platform in platforms) and (manager is None or which(manager)):
            return command
    return INSTALL_HINTS[-1][2]


def tmux_missing(installed: bool, platform: str = sys.platform, which: Which = shutil.which) -> str | None:
    """None when tmux is on the PATH muxtower runs with; else what to say, with the command that installs it."""
    if installed:
        return None
    return f"tmux is not installed: sessions can't start here. Install it: {install_hint(platform, which)}"
