"""LAN mode's keys, read from the config file alone: `lan`, `lan_networks`, `lan_name`.

They are no Settings fields: no MUXTOWER_* variable and no override reaches them, so the file that `muxtower
expose lan` writes is the one source, and the daemon reads it again whenever it changes (`signature`). A bad
entry is left out, logged; a file that does not parse turns LAN mode off until it does (`ConfigUnreadable`)."""

import logging
import os
import re
import tomllib
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path

from muxtower.lan import ALL_IPV4, private_ip
from muxtower.lan.networks import Network, parse_network

logger = logging.getLogger("muxtower.lan")

MODE_KEY, NETWORKS_KEY, NAME_KEY = "lan", "lan_networks", "lan_name"
_NAME = re.compile(r"^(?=.{1,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)*$")


class Mode(StrEnum):
    APPROVED = "approved"  # only the networks in lan_networks
    PRIVATE = "private"  # every private network this machine is on


class ConfigUnreadable(Exception):
    """The config file exists but cannot be read or parsed."""


@dataclass(frozen=True)
class LanConfig:
    mode: Mode | None = None  # None: LAN mode off
    networks: tuple[Network, ...] = field(default_factory=tuple)
    name: str | None = None
    extra_hosts: tuple[str, ...] = field(default_factory=tuple)  # the fixed listeners as the file says now

    @property
    def wildcard(self) -> bool:
        return ALL_IPV4 in self.extra_hosts


def host_name(value: object) -> str | None:
    """A DNS name as a device would type it (build-box.local), lower case, one trailing dot dropped."""
    if not isinstance(value, str):
        return None
    name = value.strip().lower().removesuffix(".")
    return name if _NAME.match(name) else None


def parse(data: dict[str, object]) -> LanConfig:
    mode: Mode | None = None
    raw_mode = data.get(MODE_KEY)
    if raw_mode is not None:
        try:
            mode = Mode(str(raw_mode))
        except ValueError:
            logger.error('ignoring lan = %r: expected "approved" or "private"; LAN mode is off', raw_mode)
    networks: list[Network] = []
    raw_networks = data.get(NETWORKS_KEY, [])
    if not isinstance(raw_networks, list):
        logger.error("ignoring lan_networks: expected an array")
        raw_networks = []
    for index, entry in enumerate(raw_networks, 1):
        network = parse_network(entry)
        if network is None:
            forms = '"<subnet> via <router> [at <MAC>]", "… via none" or "… via any"'
            logger.error("ignoring lan_networks entry %d: expected %s", index, forms)
        elif network not in networks:
            networks.append(network)
    name = None
    if (raw_name := data.get(NAME_KEY)) not in (None, ""):
        name = host_name(raw_name)
        if name is None:
            logger.error("ignoring lan_name: not a host name")
    hosts = data.get("extra_hosts", [])
    extra = tuple(h for h in hosts if h == ALL_IPV4 or private_ip(h)) if isinstance(hosts, list) else ()
    return LanConfig(mode, tuple(networks), name, extra)


def read(path: Path) -> LanConfig:
    """Blocking. No file: LAN mode off."""
    try:
        text = path.read_text()
    except FileNotFoundError:
        return LanConfig()
    except OSError as exc:
        raise ConfigUnreadable(f"{path} cannot be read: {exc.strerror or exc}") from exc
    try:
        return parse(tomllib.loads(text))
    except tomllib.TOMLDecodeError as exc:
        raise ConfigUnreadable(f"{path} does not parse: {exc}") from exc


Signature = tuple[int, int, int] | None


def signature(path: Path) -> Signature:
    """Blocking. What tells a changed file apart, a replaced one (a new inode) included; None: no file."""
    try:
        stat = os.stat(path)
    except OSError:
        return None
    return (stat.st_mtime_ns, stat.st_size, stat.st_ino)
