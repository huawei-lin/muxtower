"""Which networks LAN mode serves: `muxtower expose lan`'s flags, else its one question."""

import argparse
from collections.abc import Callable

from muxtower.lan.config import Mode
from muxtower.lan.plan import Place


def subnets(here: list[Place]) -> str:
    return ", ".join(sorted({str(p.network.subnet) for p in here}))


def _ask_mode(here: list[Place], now: Mode | None, ask: Callable[[str], str]) -> Mode:
    """Enter, the end of input or a second answer that is none keeps what is on now: never every network by itself."""
    print("Which networks should muxtower be on?")
    print(f"  1. Only this network ({subnets(here)})" if here else "  1. Only networks you approve")
    print("  2. Every network, always. LAN is plain HTTP: on other Wi-Fi (cafés, hotels), others could read your token")
    print("     and control your sessions.")
    default = Mode.PRIVATE if now is Mode.PRIVATE else Mode.APPROVED
    answers = {"": default, "1": Mode.APPROVED, "2": Mode.PRIVATE}
    for _ in range(2):
        try:
            answer = ask(f"Choice [{2 if default is Mode.PRIVATE else 1}]: ").strip()
        except EOFError:
            print()  # ends the prompt's line
            break
        if answer in answers:
            return answers[answer]
    return default


def pick_mode(
    args: argparse.Namespace, now: Mode | None, here: list[Place], ask: Callable[[str], str] | None
) -> tuple[Mode, bool]:
    """The mode, and whether the owner read the question. `ask` is None when there is nobody to ask."""
    if args.any_private:
        return Mode.PRIVATE, False
    if args.approved:
        return Mode.APPROVED, False
    if ask is not None and args.name is None and not args.no_router_network:
        return _ask_mode(here, now, ask), True
    return now or Mode.APPROVED, False
