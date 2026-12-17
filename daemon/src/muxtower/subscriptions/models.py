"""The plans reported by this owner's machines, and how much of each is used.

Each daemon reads the plans its own machine's CLIs are signed into (every five minutes, while the hub's setting
`plan_usage.enabled` is on) and a node tells its hub (`PlanReports`, the `plan_usage` event). The hub keeps the
newest report of each account and which machines use it (`PlanUsage`, `GET /v1/plan-usage`). Nothing from the
credential files goes further than this process: an account is a hash, never a name, address or token.

A machine reads its Default login (the CLIs' own folders) and each account configured for a runtime with plans
(`[[accounts]]`, read from that account's own folder): a report says which (`account_id`, null for Default),
and a configured account that cannot be read says why (`PlanLogin`). Both are fields an older hub ignores: it
lists every account it is told of as before."""

from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, Field


class Provider(StrEnum):
    """A plan family, as a runtime's TOML names it (`plan`)."""

    CLAUDE = "claude"
    CODEX = "codex"
    ANTIGRAVITY = "antigravity"


PROVIDER_LABELS = {
    Provider.CLAUDE: "Claude",
    Provider.CODEX: "Codex",
    Provider.ANTIGRAVITY: "Antigravity",
}  # each family's name as people read it
PROVIDER_LABEL = Field(default="", description="its provider's name as people read it (`provider`'s)")


class WindowKind(StrEnum):
    SESSION = "session"  # the 5-hour window
    WEEKLY = "weekly"  # the week, every model
    WEEKLY_SCOPED = "weekly_scoped"  # the week, one model (`model`)
    OTHER = "other"  # a window of another length (`seconds`)


class UsageWindow(BaseModel):
    id: str = Field(description="stable within its account: session, weekly, weekly:<model>, or <seconds>s")
    kind: WindowKind
    label: str = Field(description='in full, e.g. "5-hour session", "Week, all models", "Week, Opus"')
    model: str | None = Field(default=None, description="the model or model group for a scoped window")
    seconds: int | None = Field(default=None, description="its length, when the provider says it")
    percent: float | None = Field(default=None, description="used, 0 to 100; null: the reply had no such figure")
    resets_at: datetime | None = Field(default=None, description="null: not said")


class LoginState(StrEnum):
    MISSING = "missing"  # not signed in (no sign-in in its folder)
    EXPIRED = "expired"  # its token expired and there is nothing to renew it with: sign in again
    UNREADABLE = "unreadable"  # its sign-in file cannot be read now
    IDLE = "idle"  # signed in, its token lapsed until its CLI next runs (and renews it): nothing read yet


ACCOUNT_ID = Field(
    default=None, description="the configured account ([[accounts]]) it was read with; null: the Default login"
)
ACCOUNT_LABEL = Field(default=None, description="that account's label, else its id; null for Default")
RUNTIME = Field(default=None, description="that account's runtime; null for Default")


class PlanReport(BaseModel):
    """One account as one machine read it."""

    provider: Provider
    account: str = Field(description="the account's key: a hash of the provider's own id for it")
    plan: str | None = Field(default=None, description="e.g. max, pro, plus; null: not said")
    windows: list[UsageWindow] = Field(default_factory=list)
    limited_until: datetime | None = Field(
        default=None, description="the provider refuses this account's requests until then (rate-limited)"
    )
    observed_at: datetime = Field(description="when it was read from the provider")
    account_id: str | None = ACCOUNT_ID
    account_label: str | None = ACCOUNT_LABEL
    runtime: str | None = RUNTIME


class PlanLogin(BaseModel):
    """A configured account whose plan is not read now, and why."""

    provider: Provider
    account_id: str
    account_label: str
    runtime: str
    state: LoginState


class PlanReports(BaseModel):
    """What a node tells its hub (event `plan_usage`): every account it reads, whole, each time."""

    reports: list[PlanReport] = Field(default_factory=list)
    # Older hubs validate the whole reports list against their own Provider enum. Keep it readable.
    additional: list[PlanReport] = Field(default_factory=list)
    logins: list[PlanLogin] = Field(default_factory=list, description="configured accounts not read, and why")

    @property
    def all_reports(self) -> list[PlanReport]:
        return self.reports + self.additional


class PlanUsageSetting(BaseModel):
    """What the hub tells each node (event `plan_usage`): whether any machine reads plans."""

    enabled: bool


class PlanMachine(BaseModel):
    machine: str = Field(description="a machine signed into the account: this daemon's name or a node's")
    reported_at: datetime = Field(description="when that machine last read the account")
    account_id: str | None = ACCOUNT_ID
    account_label: str | None = ACCOUNT_LABEL


class MachineLogin(PlanLogin):
    """A configured account of one machine that is not read now (`PlanLogin`)."""

    machine: str
    provider_label: str = PROVIDER_LABEL


class PlanAccount(BaseModel):
    """An account, as the newest report of it says, and every machine using it."""

    provider: Provider
    provider_label: str = PROVIDER_LABEL
    account: str = Field(description="the account's key (a hash): show a short form of it, if any")
    plan: str | None = None
    windows: list[UsageWindow] = Field(default_factory=list)
    limited_until: datetime | None = None
    observed_at: datetime = Field(description="when the newest report was read: an old one is said with its age")
    machines: list[PlanMachine] = Field(default_factory=list)
    default: bool = Field(
        default=True,
        description="some machine reads it with its Default login; false: only through configured accounts",
    )
    label: str | None = Field(
        default=None, description="not Default: the label of the configured account that read it newest"
    )


class PlanUsage(BaseModel):
    enabled: bool = Field(description="off (the setting plan_usage.enabled): no machine reads its plans")
    accounts: list[PlanAccount] = Field(default_factory=list)
    logins: list[MachineLogin] = Field(
        default_factory=list, description="configured accounts some machine cannot read now, and why"
    )
