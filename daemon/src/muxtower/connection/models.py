"""What `GET /v1/connection` answers. Labels for the owner to read, never an input to a security decision."""

from enum import StrEnum

from pydantic import BaseModel, Field


class PathKind(StrEnum):
    LOOPBACK = "loopback"
    LAN = "lan"  # LAN mode's own listener
    DIRECT = "direct"  # another listener of this daemon, with nothing seen in between
    TAILSCALE = "tailscale"
    FUNNEL = "funnel"
    CLOUDFLARE = "cloudflare"
    PROXY = "proxy"  # something in between that does not say what it is


class Reach(StrEnum):
    """Who else could take this path. Never "private": only the app can say that (it knows the address it used)."""

    LOCAL = "local"
    NETWORK = "network"
    PUBLIC = "public"
    UNKNOWN = "unknown"


class Listener(StrEnum):
    PRIMARY = "primary"
    LAN = "lan"
    FIXED = "fixed"
    EVERY_INTERFACE = "every_interface"


class TailnetPort(BaseModel):
    port: int = Field(description="served at https://<name>:<port> and passed on to this daemon")
    funnel: bool = Field(description="Tailscale Funnel is on there: the internet reaches it too")


class Tailnet(BaseModel):
    """From this machine's own Tailscale, never from the request."""

    name: str = Field(description="this machine's name on its tailnet")
    addresses: list[str] = Field(description="its tailnet addresses")
    ports: list[TailnetPort]


class Step(BaseModel):
    text: str
    command: str | None = None


class LanReach(StrEnum):
    APPROVED = "approved"  # networks known by their router, or by all that could be read of it
    RANGES = "ranges"  # address ranges on any router among them
    EVERY = "every"


class LanShown(BaseModel):
    """LAN mode on this machine, whichever way the request came. No network, router or address is named."""

    mode: LanReach
    detail: str
    steps: list[Step] = Field(description="how the owner limits it to one network; empty: it is limited")


class TurnOffState(StrEnum):
    IDLE = "idle"
    RUNNING = "running"
    FAILED = "failed"


class TurnOffError(StrEnum):
    NEEDS_OPERATOR = "needs_operator"
    NOT_RUNNING = "not_running"
    TIMED_OUT = "timed_out"
    STILL_ON = "still_on"
    UNCONFIRMED = "unconfirmed"


class TurnOff(BaseModel):
    state: TurnOffState = TurnOffState.IDLE
    error: TurnOffError | None = None
    message: str | None = Field(default=None, description="what `error` means, in words to show")


class ConnectionPath(BaseModel):
    kind: PathKind
    reach: Reach
    reported: bool = Field(description="rests on headers alone: say it is reported by the proxy, not known")
    listener: Listener = Field(description="which of the daemon's listeners took the request")
    client: str = Field(description="the client's IP, `invalid` or `unknown`")
    detail: str
    steps: list[Step] = Field(description="how the owner turns this path off themselves; empty: nothing to turn off")
    funnel_steps: list[Step] = Field(description="how the owner turns Funnel off themselves; empty: it is not on")
    tailnet: Tailnet | None = Field(description="null: not known (no Tailscale here, or it could not be read)")
    funnel_url: str | None = Field(
        description="the public address POST /v1/connection/funnel/off can close; null when it cannot, and for the "
        "muxtower command's token"
    )
    turn_off: TurnOff
    lan: LanShown | None = Field(default=None, description="LAN mode as the config file has it; null: off")


class FunnelOff(BaseModel):
    url: str = Field(max_length=300, description="the `funnel_url` shown; 409 when it is no longer that")
