"""Plan usage, put together: this machine's reader, the book of every machine's plans, and who tells whom.

On the hub (or a daemon on its own) the reader follows the setting and fills the book with this machine's
plans, and the nodes' come in over their links. On a node it follows the hub's word (`nodes/client.py`)
and its link sends what it read (`nodes/session.py`)."""

import logging
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from muxtower.agents.account_models import AccountConfig
from muxtower.config import Settings
from muxtower.nodes.api import NodeApi
from muxtower.nodes.client import HubClient
from muxtower.nodes.hub import Nodes
from muxtower.notify.service import PushService
from muxtower.runtimes.spec import RuntimeConfig
from muxtower.settings.service import SettingsService
from muxtower.sources.remote_control.service import RemoteControlSource
from muxtower.subscriptions.antigravity_client import NativeUsage
from muxtower.subscriptions.credentials import CliLogins
from muxtower.subscriptions.models import Provider
from muxtower.subscriptions.provider_client import ProviderClient
from muxtower.subscriptions.reader import PlanReader
from muxtower.subscriptions.service import PlanBook
from muxtower.subscriptions.sources import PlanSource

logger = logging.getLogger("muxtower.plan_usage")

SETTING = "plan_usage.enabled"


def plan_sources(accounts: Sequence[AccountConfig], runtimes: Mapping[str, RuntimeConfig]) -> list[PlanSource]:
    """The configured accounts (already checked: `valid_accounts`, which leaves out Claude's on macOS) whose
    plans are read, each from its own folder. Labelled by its configured label, else its id: never the login's
    email, which is never sent."""
    sources = []
    for account in accounts:
        spec = runtimes.get(account.runtime)
        if spec is None or spec.plan is None:
            logger.info("plan usage: account %s's runtime has no plan to read", account.id)
            continue
        try:
            provider = Provider(spec.plan)  # the runtime TOML's `plan`
        except ValueError:
            logger.warning("plan usage: account %s's runtime names an unknown plan; not read", account.id)
            continue
        if provider is Provider.ANTIGRAVITY:
            continue  # no verified way to select an explicit account with the native usage command
        label = account.label or account.id
        sources.append(PlanSource(provider, account.id, label, account.runtime, account.config_dir))
    return sources


def native_usage(cli: Mapping[str, Path], runtimes: Mapping[str, RuntimeConfig], home: Path) -> NativeUsage | None:
    """Local opt-in only. No file checks or CLI calls until a poll enabled by the hub."""
    for family, path in cli.items():
        if family == Provider.ANTIGRAVITY and path.is_absolute():
            for spec in runtimes.values():
                if spec.plan == family and Path(spec.binary).name == path.name and not spec.account_home_env:
                    return NativeUsage(path, home)
        logger.warning("ignoring plan_usage.cli entry without a matching native plan reader")
    return None


def _zone(name: str) -> ZoneInfo | None:
    try:
        return ZoneInfo(name) if name else None
    except (ZoneInfoNotFoundError, ValueError):
        return None


def wire_plan_usage(
    settings: Settings, daemon_name: str, hub: HubClient, nodes: Nodes, node_api: NodeApi,
    feature_settings: SettingsService, push: PushService, remote_control: RemoteControlSource | None,
    accounts: Sequence[AccountConfig] = (), runtimes: Mapping[str, RuntimeConfig] | None = None,
) -> tuple[PlanReader, PlanBook]:  # fmt: skip
    def enabled() -> bool:  # blocking: whether this daemon is a node is read from its file
        if hub.store.load() is not None:
            return hub.plan_usage is True
        return settings.plan_usage.enabled

    sources = plan_sources(accounts, runtimes or {})
    home = Path.home()
    native = native_usage(settings.plan_usage.cli, runtimes or {}, home)
    reader = PlanReader(CliLogins(home, runtimes or {}), ProviderClient(), enabled, accounts=sources, native=native)
    book = PlanBook(push.notify_plan, lambda: _zone(settings.inbox.timezone))

    def read() -> None:
        told = reader.told()
        book.announce(book.take(daemon_name, told.all_reports, told.logins))

    reader.changed.append(read)
    nodes.plans = lambda name, data: book.heard(name, data) if settings.plan_usage.enabled else None  # a late one
    nodes.removed.append(book.forget)
    node_api.plans = reader
    hub.plan_usage_told.append(reader.wake)
    if remote_control is not None:
        remote_control.on_limit = reader.limited

    def changed(key: str, value: Any) -> None:
        if key != SETTING:
            return
        if not value:
            book.clear()
        nodes.tell_all("plan_usage", {"enabled": bool(value)})
        reader.wake()

    feature_settings.listeners.append(changed)
    return reader, book
