"""The update check, put together: on while `updates.check` is on, this daemon is no node (a node follows its
hub: `[hub] update`) and it runs a release (a source checkout has nothing to update to)."""

from typing import Any

from muxtower.config import Settings
from muxtower.infra.db import Database
from muxtower.nodes.store import HubStore
from muxtower.nodes.update import from_source
from muxtower.settings.service import SettingsService
from muxtower.updates.client import ReleaseClient
from muxtower.updates.install import detect
from muxtower.updates.repository import SqliteKnownStore
from muxtower.updates.service import UpdateCheck

SETTING = "updates.check"


def wire_update_check(
    settings: Settings, db: Database, hub_store: HubStore, feature_settings: SettingsService
) -> UpdateCheck:
    source = from_source()

    def enabled() -> bool:  # blocking: whether this daemon is a node is read from its file
        return settings.updates.check and not source and hub_store.load() is None

    check = UpdateCheck(ReleaseClient(), SqliteKnownStore(db), enabled, detect())

    def changed(key: str, value: Any) -> None:
        if key == SETTING and value:
            check.wake()

    feature_settings.listeners.append(changed)
    return check
