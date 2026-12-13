import type { SessionContext, SessionUsage, ThresholdSource, UsageTotals } from '@/lib/api/types'

/** The card's ring shows from this share of the threshold on, in the warning tone from `WARN_AT`. */
export const RING_AT = 0.7
export const WARN_AT = 0.8

/** A token count, short: 940, 9.4k, 344k, 1.2M, 41.2M. */
export function tokens(n: number): string {
  if (n < 1000) return String(Math.round(n))
  if (n < 10_000) return `${trim(n / 1000)}k`
  if (n < 999_500) return `${Math.round(n / 1000)}k`
  if (n < 10_000_000) return `${trim(n / 1_000_000, 2)}M`
  return `${trim(n / 1_000_000)}M`
}

const trim = (value: number, digits = 1) => String(Number(value.toFixed(digits)))

/** How the threshold is known, in words (the ring's label, the detail's line). */
export const SOURCE_WORDS: Record<ThresholdSource, string> = {
  setting: 'your setting',
  observed: 'learned',
  model_default: 'approximate',
  model: 'model window',
}

/** The same, said in full under the detail's figure. */
export const SOURCE_SENTENCES: Record<ThresholdSource, string> = {
  setting: 'The auto-compact window set in the agent’s settings.',
  observed: 'Where the agent last compacted on its own, for this model.',
  model_default: 'The agent’s default for this model, as muxtower knows it: approximate.',
  model: 'The model’s whole context window: the agent may compact sooner.',
}

export interface ContextRing {
  /** Share of the threshold used, 0–1 (capped at 1). */
  share: number
  percent: number
  tone: 'normal' | 'warning'
  label: string
}

/** The card's ring, or null: only with a known threshold, a fresh reading, and at least `RING_AT` of it. */
export function ringOf(context: SessionContext | null | undefined): ContextRing | null {
  if (!context || context.stale || !context.threshold) return null
  const share = Math.min(1, context.share ?? context.tokens / context.threshold) // the daemon's, held at 1
  if (share < RING_AT) return null
  const percent = Math.round(share * 100)
  const source = context.threshold_source ? ` (${SOURCE_WORDS[context.threshold_source]})` : ''
  return {
    share,
    percent,
    tone: share >= WARN_AT || context.over ? 'warning' : 'normal',
    label: context.over
      ? `Context past ${tokens(context.threshold)}${source}: it may compact on its next turn`
      : `Context ${percent}% of ${tokens(context.threshold)}${source}`,
  }
}

/** How long ago a reading was taken: "just now", "1 min ago", "5 min ago", "2 h ago", "3 d ago". */
export function readAgo(at: string, now: number = Date.now()): string {
  const minutes = Math.floor(Math.max(0, now - new Date(at).getTime()) / 60_000)
  if (minutes < 1) return 'just now'
  if (minutes < 60) return `${minutes} min ago`
  const hours = Math.floor(minutes / 60)
  if (hours < 24) return `${hours} h ago`
  return `${Math.floor(hours / 24)} d ago`
}

/** All the tokens of a total (or a day): what went in, from the cache or not, and what came out. */
export const sumOf = (t: Pick<UsageTotals, 'input' | 'cache_read' | 'cache_write' | 'output'>) =>
  t.input + t.cache_read + t.cache_write + t.output

const dollars = (usd: number) => (usd < 10 ? usd.toFixed(2) : Math.round(usd).toLocaleString('en-US'))

/** An API-price estimate in words: never a figure without a price behind it. */
export function costOf(totals: UsageTotals): string {
  if (totals.cost_usd === null || totals.cost_usd === undefined) return 'no price data'
  return `≈ $${dollars(totals.cost_usd)} (estimate)`
}

/** The agent's own recorded cost of the totals, when they show it (`recordedBy`: whose it is), else null. */
function recordedOf(totals: UsageTotals, recordedBy: string | null | undefined): number | null {
  if (!recordedBy || !totals.recorded) return null
  return totals.recorded_cost_usd ?? null
}

/** The totals' cost: what the agent itself recorded where it did ("Cost (OpenCode)"), with the API-price
 * estimate of the responses it recorded none for; else the estimate alone, as before ("API price"). */
export function costLine(totals: UsageTotals, recordedBy?: string | null): { label: string; value: string } {
  const recorded = recordedOf(totals, recordedBy)
  if (recorded === null) return { label: 'API price', value: costOf(totals) }
  const others = totals.responses - totals.recorded - (totals.unestimated ?? 0)
  const rest = totals.estimated_cost_usd
  const more = rest === null || rest === undefined || others <= 0 ? '' : ` + ≈ $${dollars(rest)} estimated for ${others} more`
  return { label: `Cost (${recordedBy})`, value: `$${dollars(recorded)}${more}` }
}

/** What a priced total leaves out, or null. */
export function unpricedOf(totals: UsageTotals, recordedBy?: string | null): string | null {
  if (recordedOf(totals, recordedBy) !== null) {
    const left = totals.unestimated ?? 0
    return left ? `${left} ${left === 1 ? 'response' : 'responses'} without a cost left out` : null
  }
  if (!totals.unpriced || totals.cost_usd === null || totals.cost_usd === undefined) return null
  return `${totals.unpriced} ${totals.unpriced === 1 ? 'response' : 'responses'} without a price left out`
}

/** A day of the chart (`YYYY-MM-DD` in the zone the daemon was asked for): "Today", else its weekday. */
export function dayLabel(day: string, today: string): string {
  if (day === today) return 'Today'
  return new Date(`${day}T12:00:00Z`).toLocaleDateString('en-US', { weekday: 'short', timeZone: 'UTC' })
}

/** Today's date in a zone, as the daemon writes a day. */
export const todayIn = (zone: string, now: number = Date.now()) =>
  new Intl.DateTimeFormat('en-CA', { timeZone: zone, year: 'numeric', month: '2-digit', day: '2-digit' }).format(now)

/** When something happened, in the zone: "Today 08:42", "Yesterday 22:10", "Dec 10 14:03". */
export function whenIn(at: string, zone: string, now: number = Date.now()): string {
  const time = new Date(at).toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit', hourCycle: 'h23', timeZone: zone })
  const day = todayIn(zone, new Date(at).getTime())
  if (day === todayIn(zone, now)) return `Today ${time}`
  if (day === todayIn(zone, now - 86_400_000)) return `Yesterday ${time}`
  return `${new Date(at).toLocaleDateString('en-US', { month: 'short', day: 'numeric', timeZone: zone })} ${time}`
}

/** The device's IANA zone, which the daemon counts days in. */
export const deviceZone = () => Intl.DateTimeFormat().resolvedOptions().timeZone

/** A percentage of a share (0–1). */
export const percentOf = (share: number) => `${Math.round(share * 100)}%`

/** The short note the owner may hand to the project's role about this session: what the view shows, in a line
 *  each. */
export function askText(sessionName: string, sessionId: string, usage: SessionUsage): string {
  const lines = [
    `Please take a look at the session "${sessionName}" (${sessionId}): its token usage, from muxtower's Context & usage view.`,
  ]
  const context = usage.context
  if (context)
    lines.push(
      context.threshold
        ? `Context: ${tokens(context.tokens)} of ${tokens(context.threshold)} (${context.threshold_source ? SOURCE_WORDS[context.threshold_source] : 'unknown source'}).`
        : `Context: ${tokens(context.tokens)}.`,
    )
  const week = (usage.days ?? []).reduce((n, d) => n + sumOf(d), 0)
  lines.push(
    `Last 7 days: ${tokens(week)} tokens, ${usage.rewrites.count} large cache ${usage.rewrites.count === 1 ? 'rewrite' : 'rewrites'}.`,
  )
  lines.push(`Since muxtower started counting it: ${tokens(sumOf(usage.lifetime))} tokens, ${costOf(usage.lifetime)}.`)
  return lines.join('\n')
}
