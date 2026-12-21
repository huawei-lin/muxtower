"""Step 3: how the phone reaches muxtower: LAN (plain HTTP, networks you approve), Tailscale (HTTPS), or later.

Applying runs the `muxtower expose` commands themselves (LAN mode in its approved-networks mode only), so their
checks, writes and words are the same. Picking one adds it; turning one off is an option of its own."""

import argparse
from collections.abc import Callable

from muxtower.cli.expose import cmd_expose, is_tailnet_url, machine_name
from muxtower.cli.expose_lan import cmd_lan
from muxtower.cli.lan_view import config_file
from muxtower.cli.setup.steps import Context, Option, Outcome, Step
from muxtower.infra.tailscale import find_tailscale
from muxtower.lan.config import ConfigUnreadable, Mode, read


def _lan(ctx: Context) -> str | None:
    """What LAN mode is set to ("approved networks (1)", "any private network"), None when off."""
    try:
        config = read(config_file(ctx.settings))
    except ConfigUnreadable as exc:
        return f"the config file cannot be read: {exc}"
    if config.mode is Mode.APPROVED:
        return f"approved networks ({len(config.networks)})"
    if config.mode is Mode.PRIVATE:
        return "any private network"
    return None


def _tailscale(ctx: Context) -> str | None:
    url = ctx.settings.public_url
    return url if is_tailnet_url(url) else None


def current(ctx: Context) -> str:
    said = []
    if lan := _lan(ctx):
        said.append(f"LAN: {lan}")
    if tailscale := _tailscale(ctx):
        said.append(f"Tailscale: {tailscale}")
    elif ctx.settings.public_url:
        said.append(f"HTTPS address: {ctx.settings.public_url}")
    return "; ".join(said) or "this machine only"


def _tailscale_detail() -> str:
    binary = find_tailscale()
    if binary is None:
        return "Tailscale is not installed here yet (https://tailscale.com/download)."
    if machine_name(binary) is None:
        return "Tailscale is not signed in here yet (`tailscale up`)."
    return "Tailscale is signed in here."


LAN = (
    "Plain HTTP: NOT encrypted, anyone on that network can read it. Only networks you approve (the one here now). "
    "No home-screen app, no notifications."
)
TAILSCALE = "HTTPS, encrypted; only devices signed in to your tailnet. App and notifications work. Phone: the app."


def options(ctx: Context) -> list[Option]:
    lan, tailscale = _lan(ctx), _tailscale(ctx)
    found = _tailscale_detail() if not tailscale else ""
    picks = []
    if not lan:
        picks.append(Option("lan", "LAN: your own network", LAN))
    if not tailscale:
        picks.append(Option("tailscale", "Tailscale", f"{TAILSCALE} {found}"))
    if not lan and not tailscale:
        picks.append(Option("both", "LAN and Tailscale"))
    if lan:
        picks.append(Option("lan_off", "Turn LAN off", "forgets approved networks, removes fixed listeners"))
    if tailscale:
        picks.append(Option("tailscale_off", "Turn Tailscale off", "stops `tailscale serve` for muxtower"))
    if lan or tailscale or ctx.settings.public_url:
        return [Option("keep", "Keep as it is"), *picks]
    later = Option("later", "Later", "nothing changes: this machine only (own domain or proxy: docs/install.md)")
    return [later, *picks]


def _expose_lan(ctx: Context, off: bool) -> int:
    args = argparse.Namespace(
        via="lan", ip=None, all=False, off=off, approved=not off, any_private=False, forget=False,
        name=None, no_router_network=[],
    )  # fmt: skip
    return cmd_lan(args, ctx.daemon, interactive=True, ask=ctx.ask)


def _expose_tailscale(ctx: Context, off: bool) -> int:
    return cmd_expose(argparse.Namespace(via="tailscale", https_port=443, off=off), ctx.daemon)


def apply(ctx: Context, option: Option) -> Outcome:
    runs: list[Callable[[], int]] = {
        "lan": [lambda: _expose_lan(ctx, False)],
        "tailscale": [lambda: _expose_tailscale(ctx, False)],
        "both": [lambda: _expose_lan(ctx, False), lambda: _expose_tailscale(ctx, False)],
        "lan_off": [lambda: _expose_lan(ctx, True)],
        "tailscale_off": [lambda: _expose_tailscale(ctx, True)],
    }.get(option.key, [])
    ok = True
    for run in runs:
        ok = run() == 0 and ok
        ctx.reload()
    return Outcome(ok)


CONNECTION = Step("connection", "Phone connection", "How should your phone reach muxtower?", current, options, apply)
