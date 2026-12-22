"""The words the app shows for a path, as given: every client says the same. Generic: no name, no address."""

from muxtower.connection.classify import EVERY_INTERFACE, Seen
from muxtower.connection.models import LanReach, LanShown, Listener, PathKind, Reach, Step, TurnOffError
from muxtower.lan.config import LanConfig, Mode

DETAILS: dict[PathKind, str] = {
    PathKind.LOOPBACK: "From the computer muxtower runs on, or through a tunnel that ends there.",
    PathKind.LAN: "Straight to muxtower's listener on your network.",
    PathKind.DIRECT: "Straight to muxtower, with nothing seen in between.",
    PathKind.TAILSCALE: "Through a proxy that says it is Tailscale.",
    PathKind.FUNNEL: "Through Tailscale Funnel: anyone on the internet can reach its sign-in.",
    PathKind.CLOUDFLARE: (
        "Through Cloudflare, at a public hostname: anyone on the internet can reach it. muxtower cannot close this "
        "path, and cannot see a sign-in gate in front of it (Cloudflare Access, a Worker)."
    ),
    PathKind.PROXY: "Through a proxy muxtower does not know: it cannot tell whether the internet reaches it.",
}
DIRECT_PUBLIC = "Straight to muxtower from the internet, over plain HTTP: anyone can reach its sign-in."
TAILSCALE_PUBLIC = "Through Tailscale, with Funnel on: anyone on the internet can reach its sign-in."


def detail(seen: Seen) -> str:
    if seen.reach is Reach.PUBLIC and seen.kind is PathKind.DIRECT:
        return DIRECT_PUBLIC
    if seen.reach is Reach.PUBLIC and seen.kind is PathKind.TAILSCALE:
        return TAILSCALE_PUBLIC
    return DETAILS[seen.kind]


CLOUDFLARE_STEPS = [
    Step(text="In Cloudflare, remove the public hostname that points at muxtower."),
    Step(text="Or stop the tunnel on the computer where it runs. Anything else it serves stops too."),
]
PROXY_STEPS = [
    Step(text="Find the proxy that serves this address, and check whether the internet reaches it."),
    Step(text="If it does, remove its route to muxtower, or let only your own network use it."),
]


def funnel_steps(ports: list[int]) -> list[Step]:
    return [
        Step(text="On the computer muxtower runs on, see what Funnel serves.", command="tailscale funnel status"),
        Step(text="If tailscale funnel runs in a terminal there, stop it."),
        *(
            Step(
                text=f"Otherwise turn off port {port}. Everything on it goes, on your tailnet too.",
                command=f"tailscale funnel --https={port} off",
            )
            for port in ports or [443]
        ),
        Step(text="Then serve muxtower on your tailnet only.", command="muxtower expose tailscale"),
    ]


RESTART = Step(text="Restart muxtower.")
FIXED_STEPS = [Step(text="Remove the fixed listeners.", command="muxtower expose lan --off"), RESTART]
HOST_STEPS = [
    Step(text="In muxtower's config file, set the address it listens on.", command='host = "127.0.0.1"'),
    RESTART,
]
LAN_STEPS = [Step(text="Turn LAN mode off.", command="muxtower expose lan --off")]  # follows the file: no restart


LAN_DETAILS: dict[LanReach, str] = {
    LanReach.APPROVED: "LAN: only approved networks.",
    LanReach.RANGES: "LAN: approved networks, and some address ranges on any router.",
    LanReach.EVERY: (
        "LAN: every network this machine joins. On Wi-Fi you don't control, others could read your token and control "
        "your sessions."
    ),
}
LIMIT = Step(text="Limit it to one network:", command="muxtower expose lan --this-network")


def lan_reach(config: LanConfig | None) -> LanReach | None:
    if config is None or config.mode is None:
        return None
    if config.mode is Mode.PRIVATE:
        return LanReach.EVERY
    return LanReach.RANGES if any(n.anywhere for n in config.networks) else LanReach.APPROVED


def lan(reach: LanReach) -> LanShown:
    return LanShown(mode=reach, detail=LAN_DETAILS[reach], steps=[] if reach is LanReach.APPROVED else [LIMIT])


def _direct_steps(listener: Listener, host: str) -> list[Step]:
    """By the setting that opened the listener: `extra_hosts`, or `host` itself."""
    by_extra = listener is Listener.FIXED or (listener is Listener.EVERY_INTERFACE and host not in EVERY_INTERFACE)
    return FIXED_STEPS if by_extra else HOST_STEPS


def steps(seen: Seen, listener: Listener, host: str, funnel: list[int]) -> list[Step]:
    public = seen.reach is Reach.PUBLIC
    by_kind: dict[PathKind, list[Step]] = {
        PathKind.CLOUDFLARE: CLOUDFLARE_STEPS,
        PathKind.PROXY: PROXY_STEPS,
        PathKind.FUNNEL: funnel_steps(funnel),
        PathKind.TAILSCALE: funnel_steps(funnel) if public else PROXY_STEPS,  # else it only says it is Tailscale
        PathKind.DIRECT: _direct_steps(listener, host) if public else [],
        PathKind.LAN: LAN_STEPS if public else [],
        PathKind.LOOPBACK: [],
    }
    return by_kind[seen.kind]


ERRORS: dict[TurnOffError, str] = {
    TurnOffError.NEEDS_OPERATOR: (
        "Tailscale did not let muxtower change it. On that computer, run: sudo tailscale set --operator=$USER"
    ),
    TurnOffError.NOT_RUNNING: "Tailscale did not answer on that computer.",
    TurnOffError.TIMED_OUT: "Tailscale took too long. It is still public.",
    TurnOffError.STILL_ON: "Tailscale did not turn it off. It is still public.",
    TurnOffError.UNCONFIRMED: "muxtower could not read Tailscale afterwards: it may still be public.",
}
