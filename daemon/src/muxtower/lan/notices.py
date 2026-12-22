"""Telling the owner when the config file widens what LAN mode exposes: it turns on, it serves any private
network, a network or an address range is approved. Agents run as the owner and can write that file; this is a
notice (Todo and a push), not a gate. The last state told is kept in the state folder, so a change made while the
daemon was stopped is told at its next start; the first run keeps the state as it is, told to no one."""

import json
import logging
import os
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from muxtower.lan.config import LanConfig, Mode

logger = logging.getLogger("muxtower.lan")

NOTIFIED_FILE = "lan-notified.json"
ANY_ROUTER = " via any"


@dataclass
class Told:
    mode: str | None = None
    networks: list[str] = field(default_factory=list)


def widening(before: Told, now: Told) -> list[str]:
    said = []
    if before.mode is None and now.mode is not None:
        said.append("LAN mode turned on" + (" for approved networks" if now.mode == Mode.APPROVED else ""))
    if now.mode == Mode.PRIVATE and before.mode != Mode.PRIVATE:
        said.append("LAN mode now serves every private network this machine joins, cafés and hotels too")
    # A MAC address added to an approval that had none narrows it.
    for network in now.networks:
        # Narrower than what was approved before: with the router's MAC address, or on a range approved already.
        wider = {network, network.partition(" at ")[0], f"{network.partition(' via ')[0]}{ANY_ROUTER}"}
        if wider & set(before.networks):
            continue
        if network.endswith(ANY_ROUTER):
            said.append(f"address range approved, on any router: {network.removesuffix(ANY_ROUTER)}")
        else:
            said.append(f"network approved: {network}")
    return said


class WideningNotices:
    def __init__(self, path: Path, tell: Callable[[str, str], object] | None) -> None:
        self.path = path
        self.tell = tell

    def seen(self, config: LanConfig) -> bool:
        """Blocking. Called with each config read that differs from the last; True when the owner was told."""
        now = Told(str(config.mode) if config.mode else None, sorted(str(n) for n in config.networks))
        try:
            raw = json.loads(self.path.read_text())
            before: Told | None = Told(raw.get("mode"), list(raw.get("networks") or []))
        except FileNotFoundError:
            before = None  # the first run: the state as it is now, told to no one
        except (OSError, ValueError, AttributeError):
            before = Told()  # unreadable: anything on counts as new
        said = widening(before, now) if before is not None else []
        told = False
        if said and self.tell is not None:
            text = (
                "muxtower's config file changed what LAN mode exposes: " + "; ".join(said) + ". "
                "If you did not do this, run `muxtower expose lan --off` on this machine."
            )
            try:
                self.tell("LAN exposure widened", text)
                told = True
            except Exception:
                logger.exception("could not tell the owner that LAN exposure widened")
        if before != now:
            _write_json(self.path, {"mode": now.mode, "networks": now.networks})
        return told


def _write_json(path: Path, data: object) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False, prefix=f".{path.name}.") as handle:
            json.dump(data, handle)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(handle.name, path)
    except OSError as exc:
        logger.warning("could not keep what LAN mode last told: %s", exc.strerror or exc)
