import { Eraser } from 'lucide-react'
import type { ReactNode } from 'react'
import { Button } from '@/components/ui/button'
import { ink, look } from '@/components/ui/intents'
import { Meter } from '@/components/ui/meter'
import { BarLegend, StackedBars, type BarSeries } from '@/components/ui/stacked-bars'
import type { SessionUsage, UsageTotals } from '@/lib/api/types'
import {
  SOURCE_SENTENCES,
  WARN_AT,
  cacheOf,
  costLine,
  dayLabel,
  percentOf,
  readAgo,
  sumOf,
  todayIn,
  tokens,
  unpricedOf,
  whenIn,
} from '../model/usage'

/** One part of the view: its heading, a quiet aside on the right, then what it holds. */
function Part({ title, aside, children }: { title: string; aside?: ReactNode; children: ReactNode }) {
  return (
    <section className="flex flex-col gap-2" aria-label={title}>
      <div className="flex items-baseline justify-between gap-2">
        <h3 className={ink.label}>{title}</h3>
        {aside ? <span className={ink.meta}>{aside}</span> : null}
      </div>
      {children}
    </section>
  )
}

/** (a) The context now: its size against where the agent compacts, how much is left, how that is known. */
export function CurrentContext({ usage, now }: { usage: SessionUsage; now: number }) {
  const context = usage.context
  const history = usage.history_read ?? null
  if (!context)
    return (
      <Part title="Current context">
        <p className={ink.hint}>
          {history !== null
            ? `Still reading its history (${history}% of the log): the context shows once that is read.`
            : 'No reading yet: its agent has not answered since muxtower began counting.'}
        </p>
      </Part>
    )
  const threshold = context.threshold ?? null
  const share = threshold ? Math.min(1, context.share ?? context.tokens / threshold) : null
  const headroom = usage.headroom ?? null
  return (
    <Part title="Current context" aside={`read ${readAgo(context.read_at, now)}`}>
      <div className="flex items-baseline gap-1.5">
        <span className={ink.title}>{tokens(context.tokens)}</span>
        {threshold ? <span className={ink.hint}>/ {tokens(threshold)} auto-compact</span> : null}
      </div>
      {share !== null ? (
        <Meter
          value={Math.round(share * 100)}
          tone={share >= WARN_AT || context.over ? 'warning' : 'normal'}
          label={`Context ${percentOf(share)} of ${tokens(threshold!)}`}
          className="h-2.5"
        />
      ) : null}
      {headroom === null ? (
        <p className={ink.hint}>Where its agent compacts is not known.</p>
      ) : context.over ? (
        <p className={ink.hint}>
          Past {context.threshold_source === 'setting' ? 'your setting of ' : ''}
          {tokens(threshold!)}: it may compact on its next turn.
        </p>
      ) : headroom > 0 ? (
        <p className={ink.hint}>
          About <span className={ink.strong}>{tokens(headroom)}</span> tokens left before it compacts on its own.
        </p>
      ) : (
        <p className={ink.hint}>At the threshold: it may compact on its next turn.</p>
      )}
      <p className={ink.meta}>
        {context.threshold_source ? SOURCE_SENTENCES[context.threshold_source] : null}
        {context.window && threshold && context.window > threshold ? ` Model window ${tokens(context.window)}.` : null}
        {context.model ? ` ${context.model}.` : null}
      </p>
      {context.stale ? <p className={ink.noteWarning}>This reading may be old: its log could not be read lately.</p> : null}
    </Part>
  )
}

/** (a′) The prompt cache: how long it is warm (counted down by this device's clock), what the next message
 *  costs, and, where writing the cache costs more than input, advice: compact while it is cached, or a fresh
 *  start once a rewrite would be much the larger. Never done by itself; Fresh start asks first
 *  (`onFreshStart`, where the session can). Left out where the cache's lifetime is not known. */
export function PromptCache({ usage, now, onFreshStart }: { usage: SessionUsage; now: number; onFreshStart?: () => void }) {
  const cache = cacheOf(usage.context, now)
  if (!cache) return null
  return (
    <Part title="Prompt cache" aside={cache.status}>
      <p className={ink.hint}>{cache.cost}</p>
      {cache.advice === 'compact' ? (
        <p className={ink.noteWarning}>Compact now while cached: it reads the context from the cache, cheaply.</p>
      ) : cache.advice === 'fresh' ? (
        <p className={ink.noteWarning}>Fresh start is cheaper: the next message writes the whole context to the cache again.</p>
      ) : null}
      {onFreshStart ? (
        <Button variant="outline" size="sm" className="self-start" onClick={onFreshStart}>
          <Eraser aria-hidden /> Fresh start
        </Button>
      ) : null}
    </Part>
  )
}

/** The four kinds of tokens, bottom of a day's bar first: cheap cache reads drawn faint. */
const KINDS = [
  { key: 'cache_read', name: 'Cache read', tone: 'faint' },
  { key: 'input', name: 'Uncached input', tone: 'accent' },
  { key: 'cache_write', name: 'Cache write', tone: 'warning' },
  { key: 'output', name: 'Output', tone: 'strong' },
] as const

/** (b) The last 7 days, a stacked bar each, with the week's totals. */
export function LastDays({ usage, now }: { usage: SessionUsage; now: number }) {
  const today = todayIn(usage.zone, now)
  const series: BarSeries[] = KINDS.map((k) => ({
    name: k.name,
    tone: k.tone,
    total: tokens((usage.days ?? []).reduce((n, d) => n + d[k.key], 0)),
  }))
  const week = (usage.days ?? []).reduce((n, d) => n + sumOf(d), 0)
  return (
    <Part title="Last 7 days" aside="this session, tokens">
      <StackedBars
        label={`Tokens per day over the last 7 days: ${tokens(week)} in all`}
        series={series}
        bars={(usage.days ?? []).map((d) => ({ label: dayLabel(d.day, today), values: KINDS.map((k) => d[k.key]) }))}
      />
      <BarLegend series={series} />
      <p className={ink.meta}>Cache reads are cheap, so they are drawn faint: cache writes and uncached input are the costly part.</p>
    </Part>
  )
}

/** (c) Requests that wrote much of their input to the cache again, by the daemon's provisional rule. */
export function CacheRewrites({ usage, now }: { usage: SessionUsage; now: number }) {
  const { count, last_at, recent = [], rule = { min_tokens: 50_000, min_share: 0.5, provisional: true } } = usage.rewrites
  return (
    <Part title="Large cache rewrites" aside={`${count} in 7 days`}>
      {count && last_at ? (
        <p className={ink.hint}>
          Last {whenIn(last_at, usage.zone, now)} · {tokens(usage.rewrites.tokens)} written in all
        </p>
      ) : (
        <p className={ink.hint}>None in the last 7 days.</p>
      )}
      {recent.length ? (
        <ul className={`${look.list} flex flex-col`} aria-label="Recent large cache rewrites">
          {recent.map((r) => (
            <li key={r.at} className="flex flex-col gap-0.5 px-3 py-2">
              <span className={ink.strong}>{whenIn(r.at, usage.zone, now)}</span>
              <span className={ink.hint}>
                Wrote {tokens(r.cache_write)}, {percentOf(r.share)} of that request’s input
              </span>
              <span className={`${ink.meta} ${ink.count}`}>
                Input {tokens(r.input)} · cache read {tokens(r.cache_read)} · cache write {tokens(r.cache_write)} · output{' '}
                {tokens(r.output)}
              </span>
            </li>
          ))}
        </ul>
      ) : null}
      <p className={ink.meta}>
        {rule.provisional ? 'A provisional rule: ' : 'The rule: '}
        over {tokens(rule.min_tokens)} written to the cache and over {percentOf(rule.min_share)} of the request’s input. Often an expired
        cache or a compaction, but a write spike alone does not tell which, or another cause: listed, not judged.
      </p>
    </Part>
  )
}

type TotalsProps = { title: string; totals: UsageTotals; now: number; zone: string; recordedBy?: string | null }

function Totals({ title, totals, now, zone, recordedBy }: TotalsProps) {
  const unpriced = unpricedOf(totals, recordedBy)
  const cost = costLine(totals, recordedBy)
  return (
    <div className="flex flex-col gap-0.5">
      <div className="flex items-baseline justify-between gap-2">
        <span className={ink.strong}>{title}</span>
        <span className={`${ink.strong} ${ink.count}`}>{tokens(sumOf(totals))} tokens</span>
      </div>
      <div className="flex items-baseline justify-between gap-2">
        <span className={ink.meta}>
          {totals.since ? `since ${whenIn(totals.since, zone, now)}` : 'nothing counted yet'} · {totals.responses.toLocaleString('en-US')}{' '}
          {totals.responses === 1 ? 'response' : 'responses'}
        </span>
        <span className={ink.meta}>
          {cost.label} {cost.value}
        </span>
      </div>
      {unpriced ? <span className={ink.meta}>{unpriced}</span> : null}
    </div>
  )
}

/** (d) The session's whole life in muxtower, and its agent's current thread (a /clear starts another). */
export function Lifetime({ usage, now }: { usage: SessionUsage; now: number }) {
  return (
    <section aria-label="Totals" className={`${look.panel} flex flex-col gap-3 p-3`}>
      <Totals title="This session" totals={usage.lifetime} now={now} zone={usage.zone} recordedBy={usage.recorded_by} />
      <Totals title="This thread" totals={usage.thread} now={now} zone={usage.zone} recordedBy={usage.recorded_by} />
      <p className={ink.meta}>{usage.plan_note}</p>
    </section>
  )
}

/** (e) Where the figures come from and what they leave out. */
export function Coverage({ usage }: { usage: SessionUsage }) {
  const { source, logs, missing, subagents_counted } = usage.coverage
  return (
    <p className={ink.meta}>
      From {source}: {logs} {logs === 1 ? 'log' : 'logs'} read{missing ? `, ${missing} missing` : ''}. Subagents{' '}
      {subagents_counted ? 'are' : 'are not'} counted.
    </p>
  )
}
