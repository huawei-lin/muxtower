"""What the API says of a session's token usage: a few numbers on `Session.context` for its card, the rest at
`GET /v1/sessions/{id}/usage`. Token counts only: plan usage (`/v1/plan-usage`) cannot be split per session."""

from datetime import date, datetime
from enum import StrEnum

from pydantic import BaseModel, Field

# Large cache rewrites (provisional, to check against real logs): a request that wrote more than this many tokens
# to the cache, and more than this share of its whole input. A write spike alone does not say why (an expired
# cache, a compaction, a changed prefix).
REWRITE_MIN_TOKENS = 50_000
REWRITE_MIN_SHARE = 0.5
RECENT_REWRITES = 20  # listed in the detail, newest first
DAYS = 7  # daily buckets in the detail


class ThresholdSource(StrEnum):
    """Where `threshold` comes from, most trusted first."""

    SETTING = "setting"  # the auto-compact window its owner set, read from the agent's settings
    OBSERVED = "observed"  # the context at the agent's last automatic compaction, for that model (this session)
    MODEL_DEFAULT = "model_default"  # the runtime's TOML's guess at the agent's own "auto" window: approximate
    MODEL = "model"  # the model's whole window, from the runtime's TOML or the agent's log


class CacheState(BaseModel):
    """Its agent's prompt cache, as its log says: how long a request keeps it, and when it goes if nothing is sent."""

    ttl_seconds: int = Field(description="how long the cache lives after a request (300 or 3600 for Claude)")
    expires_at: datetime = Field(
        description="its last response's time plus the TTL: a device counts down to it by its own clock (the "
        "response's time is after the request that refreshed it, so this can be late by that response's length)"
    )
    premium: bool = Field(
        description="writing the cache costs more than plain input (the runtime's `cache_write_premium`): only then "
        "is advice given"
    )


class SessionContext(BaseModel):
    """How full its agent's context is, for the card. Shown as pressure only with a `threshold`, while not
    `stale`."""

    tokens: int = Field(description="the context after its agent's last response: that request's whole input")
    threshold: int | None = Field(
        default=None, description="where its agent compacts, as muxtower knows it (`threshold_source`); null: unknown"
    )
    threshold_source: ThresholdSource | None = None
    share: float | None = Field(
        default=None, description="tokens over threshold, 0 to 1: never past 1 (`over` says the context passed it)"
    )
    over: bool = Field(default=False, description="the context is past the threshold (one the owner set, kept)")
    window: int | None = Field(default=None, description="the model's whole context window, where known")
    model: str | None = Field(default=None, description="the model of that response")
    read_at: datetime = Field(description="when that response was written: the reading holds until the next one")
    stale: bool = Field(
        default=False,
        description="its agent went on in a log not read yet, or its log cannot be read: the reading may be past",
    )
    cache: CacheState | None = Field(default=None, description="null: its log does not say how long its cache lives")
    fresh_start_tokens: int | None = Field(
        default=None,
        description="about what its context would be after a fresh start: its latest conversation's first response, "
        "or its first after a compaction, whichever came last; null: none seen",
    )


class ModelInUse(BaseModel):
    """The model its agent works with now, and its reasoning effort: what its log says of its last response (or, where
    the log says it, of a choice made since), else what it was started with (`tokens/in_use.py`)."""

    model: str = Field(description="as its agent names it, without the effort where its name carries one")
    effort: str | None = Field(default=None, description="null: not known, or the model takes none")


class TokenCounts(BaseModel):
    input: int = Field(default=0, description="uncached input")
    cache_read: int = 0
    cache_write: int = 0
    output: int = 0


class UsageDay(TokenCounts):
    day: date
    responses: int = 0
    rewrites: int = Field(default=0, description="large cache rewrites that day")


class UsageTotals(TokenCounts):
    responses: int = 0
    cost_usd: float | None = Field(
        default=None, description="an estimate at the runtime's listed API prices, never a bill; null: none priced"
    )
    unpriced: int = Field(default=0, description="responses of a model with no price listed: not in cost_usd")
    recorded_cost_usd: float | None = Field(
        default=None,
        description="what the agent itself recorded these responses cost (`SessionUsage.recorded_by`), summed over "
        "the `recorded` ones; null: none recorded (then `cost_usd` alone)",
    )
    recorded: int = Field(default=0, description="responses whose cost the agent recorded")
    estimated_cost_usd: float | None = Field(
        default=None,
        description="the estimate at listed API prices for the responses with no recorded cost, beside "
        "`recorded_cost_usd`; null: none of them priced",
    )
    unestimated: int = Field(
        default=0, description="responses with neither a recorded cost nor a listed price: in neither figure"
    )
    since: datetime | None = Field(default=None, description="its first response counted")


class CacheRewrite(TokenCounts):
    at: datetime
    model: str | None = None
    share: float = Field(description="cache_write over that request's whole input")


class RewriteRule(BaseModel):
    min_tokens: int = REWRITE_MIN_TOKENS
    min_share: float = REWRITE_MIN_SHARE
    provisional: bool = True


class CacheRewrites(BaseModel):
    count: int = 0
    tokens: int = Field(default=0, description="cache_write of them all")
    last_at: datetime | None = None
    recent: list[CacheRewrite] = Field(default_factory=list, description="newest first")
    rule: RewriteRule = Field(default_factory=RewriteRule)


class UsageCoverage(BaseModel):
    source: str = Field(description="what was read, as people read it: the runtime's label and its log format")
    logs: int = Field(default=0, description="logs (transcripts) read for it")
    missing: int = Field(default=0, description="logs read before that are gone now: what was counted stays")
    subagents_counted: bool = False


class SessionUsage(BaseModel):
    session_id: str
    context: SessionContext | None = None
    headroom: int | None = Field(
        default=None, description="threshold minus tokens, when both are known: never below 0 (`context.over`)"
    )
    history_read: int | None = Field(
        default=None,
        description="its current log's history is still being read: how much of it, in percent. Meanwhile there is "
        "no current `context` (what was read is weeks old); null once read to its end",
    )
    model: str | None = Field(default=None, description="the model of its last response")
    days: list[UsageDay] = Field(default_factory=list, description=f"the last {DAYS} days, oldest first")
    zone: str = Field(description="the time zone the days are in")
    lifetime: UsageTotals = Field(description="everything counted for this muxtower session, each response once")
    thread: UsageTotals = Field(description="the agent's current conversation (since its last /clear or new log)")
    rewrites: CacheRewrites
    coverage: UsageCoverage
    plan_note: str = "Plan usage is per account: it cannot be split per session."
    recorded_by: str | None = Field(
        default=None,
        description="the agent whose own recorded cost the totals' `recorded_cost_usd` is (its runtime's label), "
        "where its usage reader records one; null: an estimate only",
    )
