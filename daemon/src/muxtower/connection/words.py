"""The words the app shows for a path, as given: every client says the same. Generic: no name, no address."""

from muxtower.connection.classify import EVERY_INTERFACE, Seen
from muxtower.connection.models import Listener, PathKind, Reach, Step, TurnOffError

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


def steps(seen: Seen, listener: Listener, host: str, funnel: list[int]) -> list[Step]:
    if seen.kind is PathKind.CLOUDFLARE:
        return CLOUDFLARE_STEPS
    if seen.kind is PathKind.PROXY:
        return PROXY_STEPS
    if seen.kind is PathKind.TAILSCALE and seen.reach is not Reach.PUBLIC:
        return PROXY_STEPS  # only says it is Tailscale
    if seen.reach is not Reach.PUBLIC:
        return []
    if seen.kind is PathKind.DIRECT:
        if listener is Listener.EVERY_INTERFACE and host not in EVERY_INTERFACE:  # extra_hosts opened it
            return [Step(text="Remove the fixed listeners.", command="muxtower expose lan --off"), RESTART]
        return [Step(text="In muxtower's config file, set the address it listens on.", command='host = "127.0.0.1"'),
                RESTART]  # fmt: skip
    return funnel_steps(funnel)


ERRORS: dict[TurnOffError, str] = {
    TurnOffError.NEEDS_OPERATOR: (
        "Tailscale did not let muxtower change it. On that computer, run: sudo tailscale set --operator=$USER"
    ),
    TurnOffError.NOT_RUNNING: "Tailscale did not answer on that computer.",
    TurnOffError.TIMED_OUT: "Tailscale took too long. It is still public.",
    TurnOffError.STILL_ON: "Tailscale did not turn it off. It is still public.",
    TurnOffError.UNCONFIRMED: "muxtower could not read Tailscale afterwards: it may still be public.",
}
