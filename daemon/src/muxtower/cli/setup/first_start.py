"""When `muxtower` offers setup by itself: the first time a person runs it, at a terminal, on a machine where
nothing was set up. Never in a script, a service start, an agent's shell or inside Claude Code.

Nothing set up means: no config file (an empty one counts as set up), no device ever paired (the pairing latch),
setup never finished or declined here (`<state>/setup-done`), and no daemon answering. Without a terminal nothing
is asked; `MUXTOWER_NO_SETUP=1` turns the offer off too."""

import os
from collections.abc import Callable, Mapping
from datetime import datetime
from pathlib import Path

from muxtower.auth.latch import LATCH_FILE
from muxtower.config import Settings
from muxtower.hooks.ports import MCP_TOKEN_ENV

MARKER = "setup-done"
OPT_OUT = "MUXTOWER_NO_SETUP"


def agent_shell(env: Mapping[str, str], inside_claude: bool) -> bool:
    """Run by an agent (inside Claude Code, or in a muxtower session's shell): setup only reports there."""
    return inside_claude or bool(env.get(MCP_TOKEN_ENV))


def set_up(settings: Settings, config_file: Path) -> bool:
    """Something on disk says this machine was set up (without asking the daemon)."""
    state = settings.state_dir
    return config_file.exists() or (state / LATCH_FILE).exists() or (state / MARKER).exists()


def should_offer(
    env: Mapping[str, str],
    tty: bool,
    inside_claude: bool,
    settings: Settings,
    config_file: Path,
    running: Callable[[], bool],
) -> bool:
    if not tty or env.get(OPT_OUT) or agent_shell(env, inside_claude):
        return False
    return not set_up(settings, config_file) and not running()


def mark(state_dir: Path, word: str, now: datetime) -> None:
    """Setup finished or was declined here: `muxtower` offers it no more. 0600; no secret in it."""
    state_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = state_dir / MARKER
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as handle:
        handle.write(f"{word} {now.isoformat()}\n")
    os.chmod(path, 0o600)


OFFER = "muxtower is not set up on this machine yet. Set it up now? (about 2 minutes) [Y/n] "


def ask_to_offer(ask: Callable[[str], str]) -> bool | None:
    """True: set up now; False: no (remembered); None: no answer (Ctrl-C, end of input): asked again next time."""
    try:
        answer = ask(OFFER).strip().lower()
    except (EOFError, KeyboardInterrupt):
        print()
        return None
    return answer in ("", "y", "yes")
