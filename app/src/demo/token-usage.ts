import type { Session, SessionContext, SessionUsage } from '@/lib/api/types'
import { ago } from './scenes/session'

/** A made-up context reading for a demo session's card (`Session.context`): fake numbers only. */
export function demoContext(tokens: number, threshold = 400_000): SessionContext {
  return {
    tokens,
    threshold,
    threshold_source: 'model_default',
    share: Math.min(1, tokens / threshold),
    over: tokens > threshold,
    window: 1_000_000,
    model: 'claude-opus-5-5',
    read_at: ago(3),
    stale: false,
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
      rewrites: (seed + i) % 3 === 0 ? 1 : 0,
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
    since: ago(60 * 24 * 6),
  }
  const context = session.context ?? demoContext(120_000 * scale)
  const rewrite = { at: ago(45), model: 'claude-opus-5-5', input: 12, cache_read: 30_000, cache_write: 95_000, output: 800, share: 0.76 }
  return {
    session_id: session.id,
    context,
    headroom: context.threshold === null || context.threshold === undefined ? null : context.threshold - context.tokens,
    model: 'claude-opus-5-5',
    days,
    zone: Intl.DateTimeFormat().resolvedOptions().timeZone,
    lifetime,
    thread: { ...lifetime, responses: Math.round(lifetime.responses / 3), since: ago(180) },
    rewrites: {
      count: days.reduce((n, d) => n + d.rewrites, 0),
      tokens: 95_000 * days.reduce((n, d) => n + d.rewrites, 0),
      last_at: rewrite.at,
      recent: [rewrite],
      rule: { min_tokens: 50_000, min_share: 0.5, provisional: true },
    },
    coverage: { source: 'Claude Code logs (claude-transcript)', logs: 2, missing: 0, subagents_counted: false },
    plan_note: 'Plan usage is per account: it cannot be split per session.',
  }
}
