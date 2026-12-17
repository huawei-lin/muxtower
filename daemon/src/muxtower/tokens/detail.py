"""A session's usage in detail (`GET /v1/sessions/{id}/usage`), worked out from what the store kept: each response
once for the lifetime, the current conversation's log alone for the thread, the last DAYS days in the owner's
zone, and the large cache rewrites by the provisional rule (`models.py`). Prices from the runtime's TOML: an
estimate (`cost_usd`, of every response priced, as before). Where the agent recorded a response's cost itself
(its reader `records_cost`), that figure is kept apart (`recorded_cost_usd`), and the estimate covers only the
responses it recorded none for (`estimated_cost_usd`)."""

import os
from collections.abc import Iterable
from datetime import date, datetime, timedelta, tzinfo

from muxtower.tokens.models import (
    DAYS,
    RECENT_REWRITES,
    REWRITE_MIN_SHARE,
    REWRITE_MIN_TOKENS,
    CacheRewrite,
    CacheRewrites,
    SessionContext,
    SessionUsage,
    UsageCoverage,
    UsageDay,
    UsageTotals,
)
from muxtower.tokens.readers import USAGE_READERS
from muxtower.tokens.spec import UsageConfig
from muxtower.tokens.store import LogRead, Row

MILLION = 1_000_000


def is_rewrite(row: Row) -> bool:
    whole = row.input + row.cache_read + row.cache_write
    return row.cache_write > REWRITE_MIN_TOKENS and whole > 0 and row.cache_write / whole > REWRITE_MIN_SHARE


def totals(rows: Iterable[Row], usage: UsageConfig) -> UsageTotals:
    found = UsageTotals()
    cost, priced = 0.0, 0
    recorded, rest, rest_priced = 0.0, 0.0, 0
    for row in rows:
        found.input += row.input
        found.cache_read += row.cache_read
        found.cache_write += row.cache_write
        found.output += row.output
        found.responses += 1
        found.since = min(found.since or row.at, row.at)
        if row.cost is not None:
            recorded += row.cost
            found.recorded += 1
        estimate = _estimate(row, usage)
        if estimate is None:
            found.unpriced += 1
            found.unestimated += row.cost is None
            continue
        cost += estimate
        priced += 1
        if row.cost is None:
            rest += estimate
            rest_priced += 1
    found.cost_usd = round(cost, 4) if priced else None
    found.recorded_cost_usd = round(recorded, 4) if found.recorded else None
    found.estimated_cost_usd = round(rest, 4) if rest_priced else None
    return found


def _estimate(row: Row, usage: UsageConfig) -> float | None:
    """What a response would cost at its model's listed API prices; None: no price listed."""
    entry = usage.model(row.model)
    if entry is None or not entry.priced:
        return None
    assert entry.input is not None and entry.cache_read is not None
    assert entry.cache_write is not None and entry.output is not None
    return (row.input * entry.input + row.cache_read * entry.cache_read + row.cache_write * entry.cache_write
            + row.output * entry.output) / MILLION  # fmt: skip


def days(rows: Iterable[Row], zone: tzinfo, today: date) -> list[UsageDay]:
    first = today - timedelta(days=DAYS - 1)
    found = {first + timedelta(days=i): UsageDay(day=first + timedelta(days=i)) for i in range(DAYS)}
    for row in rows:
        day = found.get(row.at.astimezone(zone).date())
        if day is None:
            continue
        day.input += row.input
        day.cache_read += row.cache_read
        day.cache_write += row.cache_write
        day.output += row.output
        day.responses += 1
        day.rewrites += is_rewrite(row)
    return list(found.values())


def rewrites(rows: Iterable[Row]) -> CacheRewrites:
    found = [r for r in rows if is_rewrite(r)]
    recent = sorted(found, key=lambda r: r.at, reverse=True)[:RECENT_REWRITES]
    return CacheRewrites(
        count=len(found), tokens=sum(r.cache_write for r in found), last_at=recent[0].at if recent else None,
        recent=[
            CacheRewrite(at=r.at, model=r.model, input=r.input, cache_read=r.cache_read, cache_write=r.cache_write,
                         output=r.output, share=round(r.cache_write / (r.input + r.cache_read + r.cache_write), 3))
            for r in recent
        ],
    )  # fmt: skip


def detail(
    session_id: str, usage: UsageConfig, rows: list[Row], thread_rows: list[Row], logs: list[LogRead],
    context: SessionContext | None, source: str, zone: tzinfo, zone_name: str, now: datetime,
    history_read: int | None = None,
) -> SessionUsage:  # fmt: skip
    """`thread_rows`: the current conversation's; `logs`: every log read, the current one last; `history_read`:
    how much of the current log is read while it is still being caught up with."""
    last = USAGE_READERS[usage.reader](logs[-1].state).reading() if logs else None
    headroom = max(0, context.threshold - context.tokens) if context and context.threshold is not None else None
    reader = USAGE_READERS[usage.reader](None)
    return SessionUsage(
        session_id=session_id, context=context, headroom=headroom, model=last.model if last else None,
        history_read=history_read,
        days=days(rows, zone, now.astimezone(zone).date()), zone=zone_name,
        lifetime=totals(rows, usage), thread=totals(thread_rows, usage), rewrites=rewrites(rows),
        coverage=UsageCoverage(
            source=source, logs=len(logs), missing=sum(not os.path.exists(log.path) for log in logs),
            subagents_counted=reader.subagents_counted,
        ),
    )  # fmt: skip
