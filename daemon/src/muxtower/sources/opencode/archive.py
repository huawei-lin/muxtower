"""An ended OpenCode session, kept to read: its locator (`<opencode.db>#<ses_…>`, the archive record's
"transcript") and its conversation, read whole from OpenCode's store (`store_db.py`) as the live pane showed it
(`items.py`). The `opencode-db` format of `sessions/transcript_formats.py`."""

import os
import time
from datetime import datetime
from pathlib import Path

from muxtower.errors import Unavailable
from muxtower.sources.opencode.items import OpenCodeItems
from muxtower.sources.opencode.store_db import has_session, read_session, sessions_in

SEPARATOR = "#"
SETTLE_NS = 2_000_000_000
STORE = Path("opencode") / "opencode.db"  # under the data home ($XDG_DATA_HOME, else ~/.local/share)


def store_path(env: dict[str, str] | None = None, home: Path | None = None) -> Path:
    """OpenCode's store, as an OpenCode started with this environment uses it."""
    data = (env if env is not None else os.environ).get("XDG_DATA_HOME")
    return (Path(data) if data else (home or Path.home()) / ".local" / "share") / STORE


def locate(agent_id: str, env: dict[str, str] | None = None, home: Path | None = None) -> str | None:
    """Where the ended session `agent_id` (`ses_…`) is kept; None when its store is not there."""
    db = store_path(env, home)
    if not agent_id or SEPARATOR in agent_id or not db.is_file():
        return None
    return f"{db}{SEPARATOR}{agent_id}"


def find(
    cwd: str, since: datetime, until: datetime, updated_by: datetime | None = None,
    env: dict[str, str] | None = None, home: Path | None = None,
) -> list[str]:  # fmt: skip
    """Blocking. The top-level sessions OpenCode started in `cwd` between `since` and `until`, and last written to
    by `updated_by` (default: `until`): the candidates for a pane whose session id muxtower never learnt. OpenCode
    stores the folder resolved (a symlinked cwd is kept as its target), so both are asked. [] when its store is
    not there or cannot be read (logged once per file)."""
    db = store_path(env, home)
    if not cwd or not db.is_file():
        return []
    try:
        real = os.path.realpath(cwd)
    except (OSError, ValueError):
        real = cwd
    span = (_ms(since), _ms(until), _ms(updated_by or until))
    try:
        return sessions_in(db, (cwd, real), *span)
    except Unavailable:
        return []


def _ms(at: datetime) -> int:
    return int(at.timestamp() * 1000)


def session_of(locator: str) -> str | None:
    """The OpenCode session a locator names."""
    _, sep, session = locator.rpartition(SEPARATOR)
    return session if sep and session else None


def kept(locator: str) -> bool:
    """Blocking. Whether OpenCode still keeps the conversation a locator names: False when it was deleted there,
    or its store is gone or cannot be read."""
    db, _, session = locator.rpartition(SEPARATOR)
    if not session or not db:
        return False
    try:
        return has_session(Path(db), session)
    except Unavailable:
        return False


def stamp(locator: str) -> object | None:
    """What changes when OpenCode writes its store: the database and its write-ahead log (a delete is in the log
    alone until it is checkpointed). None while either was written within the last `SETTLE_NS`: a file's clock is
    too coarse to tell a second write from the first."""
    db = locator.rpartition(SEPARATOR)[0]
    found: list[tuple[int, int, int] | None] = []
    for path in (db, f"{db}-wal"):
        try:
            st = os.stat(path)
        except OSError:
            found.append(None)
            continue
        if time.time_ns() - st.st_mtime_ns <= SETTLE_NS:
            return None
        found.append((st.st_ino, st.st_mtime_ns, st.st_size))
    return tuple(found)


def stored(locator: str) -> OpenCodeItems:
    """Blocking. Its conversation, read whole in one snapshot. Unavailable when it cannot be read."""
    db, _, session = locator.rpartition(SEPARATOR)
    items = OpenCodeItems(session)
    items.load(read_session(Path(db), session).messages)
    return items
