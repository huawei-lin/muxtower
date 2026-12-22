"""Which networks LAN mode serves: `muxtower expose lan`'s flags, else its one question."""

import argparse
import textwrap
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from enum import Enum
from ipaddress import IPv4Network

from muxtower.lan.config import LanConfig, Mode
from muxtower.lan.networks import by_range
from muxtower.lan.plan import Place

WIDTH = 110


class Choice(Enum):
    AS_NOW = "as now"  # each network keeps its kind of approval; a new one is approved by its router
    ROUTER = "1"
    RANGE = "2"
    EVERY = "3"


@dataclass(frozen=True)
class Picked:
    choice: Choice
    asked: bool = False  # the owner just read the question, risks included

    def mode(self, now: Mode | None) -> Mode:
        if self.choice is Choice.AS_NOW:
            return now or Mode.APPROVED
        return Mode.PRIVATE if self.choice is Choice.EVERY else Mode.APPROVED


# --- how much an address range tells ---------------------------------------------------------------------------

# Ranges that routers and hotspots come with. It only picks the words: any range can be met elsewhere.
_THIRD = (0, 1, 2, 3, 4, 5, 8, 10, 11, 18, 20, 31, 43, 50, 68, 86, 88, 100, 123, 124, 137, 178, 188, 254)
COMMON = (
    *(IPv4Network(f"192.168.{x}.0/24") for x in _THIRD),
    *(IPv4Network(f"{x}.0/24") for x in ("10.0.0", "10.0.1", "10.1.1", "10.1.10", "10.10.10", "172.16.0")),
)
IPHONE = IPv4Network("172.20.10.0/28")

COMMON_RISK = (
    "Many home, café and hotel networks use these addresses. On any of them, others could read your token and "
    "control your sessions."
)
IPHONE_RISK = "Every iPhone hotspot uses these addresses, so anyone's would get LAN too."
RISK = "On another network using the same addresses, others could read your token and control your sessions."


def range_risk(here: Iterable[Place]) -> str:
    """The risk of approving the ranges here, in one sentence: the widest one's."""
    ranges = {place.network.subnet for place in here}
    if any(r.prefixlen < 24 or any(r.overlaps(common) for common in COMMON) for r in ranges):
        return COMMON_RISK
    return IPHONE_RISK if any(r.overlaps(IPHONE) for r in ranges) else RISK


# --- the question ----------------------------------------------------------------------------------------------


def subnets(here: Iterable[Place]) -> str:
    return ", ".join(sorted({str(place.network.subnet) for place in here}))


def _option(number: int, text: str) -> None:
    print(textwrap.fill(text, WIDTH, initial_indent=f"  {number}. ", subsequent_indent="     "))


def _default(here: list[Place], now: LanConfig) -> str:
    if now.mode is Mode.PRIVATE:
        return Choice.EVERY.value
    if not here and any(n.anywhere for n in now.networks):
        return Choice.AS_NOW.value  # Enter keeps the ranges, 1 ends them
    kinds = {by_range(place.network, now.networks) for place in here}
    if len(kinds) > 1:
        return Choice.AS_NOW.value
    return Choice.RANGE.value if kinds == {True} else Choice.ROUTER.value


def _ask(here: list[Place], now: LanConfig, ask: Callable[[str], str]) -> Choice:
    """Enter, the end of input or a second answer that is none keeps what is on now: they never widen."""
    at = subnets(here)
    print("Which networks should muxtower be on?")
    if not here:
        _option(1, "Only networks you approve")
    elif "," in at:
        _option(1, f"Only these networks ({at})")
        _option(2, f"These address ranges, wherever they appear ({at}). {range_risk(here)}")
    else:
        _option(1, f"Only this network ({at})")
        _option(2, f"This address range, wherever it appears ({at}). {range_risk(here)}")
    _option(
        3,
        "Every network, always. LAN is plain HTTP: on other Wi-Fi (cafés, hotels), others could read your token and "
        "control your sessions.",
    )
    answers = {"": Choice.AS_NOW, "1": Choice.ROUTER, "3": Choice.EVERY} | ({"2": Choice.RANGE} if here else {})
    for _ in range(2):
        try:
            answer = ask(f"Choice [{_default(here, now)}]: ").strip()
        except EOFError:
            print()  # ends the prompt's line
            break
        if answer in answers:
            return answers[answer]
    return Choice.AS_NOW


def pick(args: argparse.Namespace, now: LanConfig, here: list[Place], ask: Callable[[str], str] | None) -> Picked:
    """`ask` is None when there is nobody to ask."""
    if args.any_private:
        return Picked(Choice.EVERY)
    if args.this_range:
        return Picked(Choice.RANGE)
    if args.approved:
        return Picked(Choice.ROUTER)
    if ask is not None and args.name is None and not args.no_router_network:
        return Picked(_ask(here, now, ask), asked=True)
    return Picked(Choice.AS_NOW)
