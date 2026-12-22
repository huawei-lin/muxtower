import json
from dataclasses import asdict
from pathlib import Path
from typing import Any

from muxtower.concierge.ports import ConciergeState
from muxtower.hooks.relay import write_private

CONCIERGE_FILES = "concierge"  # its private files' folder, in the state directory


def _tables(value: object) -> dict[str, dict[str, Any]]:
    """Its entries that are tables: a bad one goes alone."""
    return {k: v for k, v in value.items() if isinstance(v, dict)} if isinstance(value, dict) else {}


class FileConciergeStore:
    """The concierge's session id, how it was started and its watch list (they survive restarts), and its private
    files."""

    def __init__(self, path: Path, files_dir: Path) -> None:
        self.path = path
        self.files_dir = files_dir

    def write_private(self, name: str, content: str) -> Path:
        """0600 from its first moment; one already there, however loose, is replaced (`hooks/relay.py`)."""
        return write_private(self.files_dir / name, content)

    def remove_private(self, name: str) -> None:
        (self.files_dir / name).unlink(missing_ok=True)

    def load(self) -> ConciergeState:
        try:
            data = json.loads(self.path.read_text())
            return ConciergeState(
                session_id=data.get("session_id"),
                watched=list(data.get("watched") or []),
                names=dict(data.get("names") or {}),
                seen={k: list(v) for k, v in (data.get("seen") or {}).items()},
                cursors={k: int(v) for k, v in (data.get("cursors") or {}).items()},
                told=_tables(data.get("told")),
                launch=int(data.get("launch") or 0),
                stamp=data.get("stamp") or None,
                token_retired=bool(data.get("token_retired")),
                version_noticed=data.get("version_noticed") or None,
                name=data.get("name") if isinstance(data.get("name"), str) else None,
            )
        except (OSError, ValueError, AttributeError, TypeError):
            return ConciergeState()

    def save(self, state: ConciergeState) -> None:
        write_private(self.path, json.dumps(asdict(state)))
