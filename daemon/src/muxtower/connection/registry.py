"""Which headers say what stands between a device and the daemon. Only their presence is read: no value is kept,
logged or returned. The classifier walks this table in order and knows no header itself; a new kind is a row.

A header may make a path look more public, never more private: whoever writes one could be anyone (a proxy on this
machine passes a visitor's `Tailscale-User-Login` straight through)."""

from dataclasses import dataclass

from muxtower.connection.models import PathKind, Reach


@dataclass(frozen=True)
class Hint:
    kind: PathKind
    reach: Reach
    headers: frozenset[str]  # any of them, lower case


HINTS: tuple[Hint, ...] = (
    Hint(PathKind.CLOUDFLARE, Reach.PUBLIC, frozenset({"cf-connecting-ip", "cf-ray"})),
    Hint(PathKind.FUNNEL, Reach.PUBLIC, frozenset({"tailscale-funnel-request"})),
    Hint(
        PathKind.TAILSCALE,
        Reach.UNKNOWN,
        frozenset(
            {"tailscale-user-login", "tailscale-user-name", "tailscale-user-profile-pic", "tailscale-headers-info"}
        ),
    ),
    Hint(
        PathKind.PROXY,
        Reach.UNKNOWN,
        frozenset({"x-forwarded-for", "x-forwarded-host", "x-forwarded-proto", "forwarded", "x-real-ip"}),
    ),
)
