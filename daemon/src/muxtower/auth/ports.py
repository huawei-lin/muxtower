from datetime import datetime
from typing import Protocol

from pydantic import BaseModel

# The token the `muxtower` command uses on this machine (`builders.local_cli_token`, a file in the state folder):
# not the owner's, as any process of theirs, an agent's too, can read that file (`auth/deps.py`, `mcp/caller.py`).
# Anything that treats it apart (the hub's update from the app refuses it) imports this, so a rename cannot quietly
# open a door.
CLI_TOKEN_NAME = "local-cli"  # noqa: S105 - a device name, not a secret


class DeviceToken(BaseModel):
    id: int
    name: str
    created_at: datetime
    last_used_at: datetime | None


class TokenRepository(Protocol):
    def add(self, name: str, token_hash: str, created_at: datetime) -> DeviceToken: ...
    def list(self) -> list[DeviceToken]: ...
    def find_by_hash(self, token_hash: str) -> DeviceToken | None: ...
    def touch(self, token_id: int, at: datetime) -> None: ...
    def remove(self, name: str) -> bool: ...
