import type { Session, SessionContext, SessionUsage } from '@/lib/api/types'
import { ago } from './scenes/session'

/** A demo context's prompt cache: its TTL and how long ago its last response was (null: its lifetime unknown). */
export type DemoCache = { ttlMinutes: number; minutesAgo: number } | null

/** A made-up context reading for a demo session's card (`Session.context`): fake numbers only. By default a
 *  1-hour cache from its last response 3 minutes ago (the card's Prompt cache, the avatar's tip count down from it). */
export function demoContext(tokens: number, threshold = 400_000, cache: DemoCache = { ttlMinutes: 60, minutesAgo: 3 }): SessionContext {
  return {
    tokens,
    threshold,
    threshold_source: 'model_default',
    share: Math.min(1, tokens / threshold),
    over: tokens > threshold,
    window: 1_000_000,
    model: 'claude-opus-5-5',
    read_at: ago(cache?.minutesAgo ?? 3),
    stale: false,
    cache: cache && {
      ttl_seconds: cache.ttlMinutes * 60,
      expires_at: new Date(Date.parse(ago(cache.minutesAgo)) + cache.ttlMinutes * 60_000).toISOString(),
      premium: true,
    },
    fresh_start_tokens: 25_000,
  }
}

const DAY = 86_400_000

/** `GET /v1/sessions/{id}/usage` for a demo session, as the daemon shapes it: made-up numbers, steady per session. */
export function demoUsage(session: Session): SessionUsage {
  const seed = [...session.id].reduce((n, c) => n + c.charCodeAt(0), 0)
  const scale = 1 + (seed % 5)
  const today = new Date()
  const days = Array.from({ length: 7 }, (_, i) => {
    const day = new Date(today.getTime() - (6 - i) * DAY).toISOString().slice(0, 10)
    const k = scale * (1 + ((seed + i) % 4))
    return {
      day,
      input: 40_000 * k,
      cache_read: 2_500_000 * k,
      cache_write: 180_000 * k,
      output: 30_000 * k,
      responses: 60 * k,
      rewrites: i === 6 || i === 5 || i === 3 ? 1 : 0,
    }
  })
  const sum = (key: 'input' | 'cache_read' | 'cache_write' | 'output') => days.reduce((n, d) => n + d[key], 0)
  const lifetime = {
    input: sum('input'),
    cache_read: sum('cache_read'),
    cache_write: sum('cache_write'),
    output: sum('output'),
    responses: days.reduce((n, d) => n + d.responses, 0),
    cost_usd: 42.5 * scale,
    unpriced: 0,
    recorded: 0,
    unestimated: 0,
    since: ago(60 * 24 * 6),
  }
  const context = session.context ?? demoContext(120_000 * scale)
  const recent = [
    { at: ago(45), model: 'claude-opus-5-5', input: 14, cache_read: 30_000, cache_write: 312_000, output: 900, share: 0.91 },
    { at: ago(60 * 13), model: 'claude-opus-5-5', input: 9, cache_read: 38_000, cache_write: 280_000, output: 1_200, share: 0.88 },
    { at: ago(60 * 70), model: 'claude-opus-5-5', input: 20, cache_read: 54_000, cache_write: 96_000, output: 700, share: 0.64 },
  ]
  return {
    session_id: session.id,
    context,
    headroom: context.threshold === null || context.threshold === undefined ? null : context.threshold - context.tokens,
    model: 'claude-opus-5-5',
    days,
    zone: Intl.DateTimeFormat().resolvedOptions().timeZone,
    lifetime,
    thread: {
      input: Math.round(lifetime.input / 5),
      cache_read: Math.round(lifetime.cache_read / 5),
      cache_write: Math.round(lifetime.cache_write / 5),
      output: Math.round(lifetime.output / 5),
      responses: Math.round(lifetime.responses / 5),
      cost_usd: Math.round(lifetime.cost_usd / 5),
      unpriced: 0,
      recorded: 0,
      unestimated: 0,
      since: ago(180),
    },
    rewrites: {
      count: recent.length,
      tokens: recent.reduce((n, r) => n + r.cache_write, 0),
      last_at: recent[0]!.at,
      recent,
      rule: { min_tokens: 50_000, min_share: 0.5, provisional: true },
    },
    coverage: { source: 'Claude Code logs (claude-transcript)', logs: 2, missing: 0, subagents_counted: false },
    plan_note: 'Plan usage is per account: it cannot be split per session.',
  }
}
