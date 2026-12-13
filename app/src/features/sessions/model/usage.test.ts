import { describe, expect, it } from 'vitest'
import type { SessionContext, SessionUsage, UsageTotals } from '@/lib/api/types'
import { askText, costLine, costOf, dayLabel, readAgo, ringOf, todayIn, tokens, unpricedOf, whenIn } from './usage'

const NOW = Date.parse('2026-12-11T10:00:00Z')
const at = (minutes: number) => new Date(NOW - minutes * 60_000).toISOString()
const context = (tokens: number, more: Partial<SessionContext> = {}): SessionContext => ({
  tokens,
  threshold: 400_000,
  threshold_source: 'model_default',
  window: 1_000_000,
  model: 'claude-test-1',
  read_at: at(1),
  stale: false,
  share: null,
  over: false,
  ...more,
})
const totals = (more: Partial<UsageTotals> = {}): UsageTotals => ({
  input: 10,
  cache_read: 1_000_000,
  cache_write: 50_000,
  output: 2_000,
  responses: 12,
  cost_usd: 3.456,
  unpriced: 0,
  recorded: 0,
  unestimated: 0,
  since: at(600),
  ...more,
})

describe('the card ring', () => {
  it('shows only from 70% of a known threshold, on a fresh reading', () => {
    expect(ringOf(null)).toBeNull()
    expect(ringOf(context(279_000))).toBeNull() // 69.75%
    expect(ringOf(context(380_000, { stale: true }))).toBeNull()
    expect(ringOf(context(380_000, { threshold: null, threshold_source: null }))).toBeNull()
    expect(ringOf(context(280_000))).toMatchObject({ percent: 70, tone: 'normal' })
  })

  it('turns to the warning tone from 80%, and fills no further than full', () => {
    expect(ringOf(context(319_000))?.tone).toBe('normal')
    expect(ringOf(context(320_000))?.tone).toBe('warning')
    expect(ringOf(context(520_000))).toMatchObject({ percent: 100, share: 1, tone: 'warning' })
    // The daemon's share is used, held at 1; past an owner's setting it says so.
    const over = context(487_000, { threshold: 300_000, threshold_source: 'setting', share: 1, over: true })
    expect(ringOf(over)).toMatchObject({
      percent: 100,
      tone: 'warning',
      label: 'Context past 300k (your setting): it may compact on its next turn',
    })
  })

  it('says its share, the threshold and how the threshold is known', () => {
    expect(ringOf(context(332_000))?.label).toBe('Context 83% of 400k (approximate)')
    expect(ringOf(context(332_000, { threshold_source: 'observed' }))?.label).toBe('Context 83% of 400k (learned)')
    expect(ringOf(context(250_000, { threshold: 300_000, threshold_source: 'setting' }))?.label).toBe('Context 83% of 300k (your setting)')
    expect(ringOf(context(900_000, { threshold: 1_000_000, threshold_source: 'model' }))?.label).toBe('Context 90% of 1M (model window)')
  })
})

describe('the detail’s figures', () => {
  it('writes token counts short', () => {
    expect([940, 9_400, 56_000, 344_000, 999_499, 999_500, 1_250_000, 41_234_567].map(tokens)).toEqual([
      '940',
      '9.4k',
      '56k',
      '344k',
      '999k',
      '1M',
      '1.25M',
      '41.2M',
    ])
  })

  it('says how long ago a reading was', () => {
    expect([0, 1, 7, 59, 61, 60 * 30].map((m) => readAgo(at(m), NOW))).toEqual([
      'just now',
      '1 min ago',
      '7 min ago',
      '59 min ago',
      '1 h ago',
      '1 d ago',
    ])
  })

  it('labels a price as an estimate, and never makes one up', () => {
    expect(costOf(totals())).toBe('≈ $3.46 (estimate)')
    expect(costOf(totals({ cost_usd: 1234.5 }))).toBe('≈ $1,235 (estimate)')
    expect(costOf(totals({ cost_usd: null, unpriced: 12 }))).toBe('no price data')
    expect(unpricedOf(totals({ cost_usd: null, unpriced: 12 }))).toBeNull()
    expect(unpricedOf(totals({ unpriced: 2 }))).toBe('2 responses without a price left out')
  })

  it('shows the agent’s own recorded cost, with the estimate only of what it recorded none for', () => {
    // An estimate alone (Claude Code, Codex, or an older daemon): as before, whoever the daemon names.
    expect(costLine(totals())).toEqual({ label: 'API price', value: '≈ $3.46 (estimate)' })
    expect(costLine(totals(), 'OpenCode')).toEqual({ label: 'API price', value: '≈ $3.46 (estimate)' })
    // Every response recorded: its own figure, not called an estimate.
    const all = totals({ recorded: 12, recorded_cost_usd: 1.5, estimated_cost_usd: null })
    expect(costLine(all, 'OpenCode')).toEqual({ label: 'Cost (OpenCode)', value: '$1.50' })
    // Some recorded none (a subscription's 0): the estimate of those beside it; one in neither is left out.
    const some = totals({ recorded: 8, recorded_cost_usd: 12.345, estimated_cost_usd: 0.4, unestimated: 1, unpriced: 3 })
    expect(costLine(some, 'OpenCode')).toEqual({ label: 'Cost (OpenCode)', value: '$12 + ≈ $0.40 estimated for 3 more' })
    expect(unpricedOf(some, 'OpenCode')).toBe('1 response without a cost left out')
    expect(unpricedOf(all, 'OpenCode')).toBeNull()
    // Fields an older daemon does not send: the estimate.
    const older = { ...totals() } as Partial<ReturnType<typeof totals>>
    delete older.recorded
    expect(costLine(older as ReturnType<typeof totals>, 'OpenCode').label).toBe('API price')
  })

  it('names days and times in the zone the daemon counted in', () => {
    expect(todayIn('UTC', NOW)).toBe('2026-12-11')
    expect(todayIn('Pacific/Auckland', NOW)).toBe('2026-12-11')
    expect(todayIn('America/Los_Angeles', NOW)).toBe('2026-12-11')
    expect(dayLabel('2026-12-11', '2026-12-11')).toBe('Today')
    expect(dayLabel('2026-12-07', '2026-12-11')).toBe('Mon')
    expect(whenIn('2026-12-11T08:42:00Z', 'UTC', NOW)).toBe('Today 08:42')
    expect(whenIn('2026-12-10T22:10:00Z', 'UTC', NOW)).toBe('Yesterday 22:10')
    expect(whenIn('2026-12-08T14:03:00Z', 'UTC', NOW)).toBe('Dec 8 14:03')
    expect(whenIn('2026-12-10T22:10:00Z', 'Asia/Tokyo', NOW)).toBe('Today 07:10')
  })

  it('makes the note for the PM from what is shown', () => {
    const usage = {
      context: context(344_000),
      days: [{ day: '2026-12-11', input: 10, cache_read: 1_000_000, cache_write: 312_000, output: 2_000, responses: 3, rewrites: 1 }],
      lifetime: totals({ cost_usd: null }),
      rewrites: { count: 1 },
    } as unknown as SessionUsage
    expect(askText('photo-album TL', 's1', usage).split('\n')).toEqual([
      'Please take a look at the session "photo-album TL" (s1): its token usage, from muxtower\'s Context & usage view.',
      'Context: 344k of 400k (approximate).',
      'Last 7 days: 1.31M tokens, 1 large cache rewrite.',
      'Since muxtower started counting it: 1.05M tokens, no price data.',
    ])
  })
})
