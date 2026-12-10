import type { ConversationItem } from '@/lib/api/types'
import type { Row } from './rows'

/** A pause this long between two messages gets a quiet time of its own. */
export const GAP_MS = 10 * 60_000

// Made once: a formatter built per call costs about a tenth of a millisecond, too much for 400 rows.
const CLOCK = new Intl.DateTimeFormat('en-GB', { hour: '2-digit', minute: '2-digit' })
const CLOCK_SECONDS = new Intl.DateTimeFormat('en-GB', { hour: '2-digit', minute: '2-digit', second: '2-digit' })
const DAY = new Intl.DateTimeFormat('en-US', { weekday: 'short', month: 'short', day: 'numeric' })
const DAY_YEAR = new Intl.DateTimeFormat('en-US', { weekday: 'short', month: 'short', day: 'numeric', year: 'numeric' })

/** A time as the source gave it (`at`); none for an item without one (a headless Codex item, a message
 *  still being sent), rather than a guessed one. */
export function timeOf(at: string | null | undefined): Date | undefined {
  if (!at) return undefined
  const d = new Date(at)
  return Number.isNaN(d.getTime()) ? undefined : d
}

/** A clock time, 24 h, in this device's zone, as the plan-usage chip says it: "14:32". */
export const clock = (d: Date) => CLOCK.format(d)

const dayStart = (d: Date) => new Date(d).setHours(0, 0, 0, 0)

/** A day for people: "Today", "Yesterday", "Thu, Nov 27", or with its year when not this one's. */
export function dayLabel(d: Date, now: Date) {
  const days = Math.round((dayStart(now) - dayStart(d)) / 86_400_000)
  if (days === 0) return 'Today'
  if (days === 1) return 'Yesterday'
  return (d.getFullYear() === now.getFullYear() ? DAY : DAY_YEAR).format(d)
}

/** The whole time of a message, made only when it is asked for: "Thu, Nov 27, 2026, 16:02:31". */
export function fullTime(at: string) {
  const d = timeOf(at)
  return d ? `${DAY_YEAR.format(d)}, ${CLOCK_SECONDS.format(d)}` : ''
}

/** When a row starts and ends: an item's time, or a tool run / collapsed step group's first and last. */
function span(row: Row): [Date, Date] | undefined {
  if (row.kind === 'steps') {
    const items = row.rows.flatMap((r) => (r.kind === 'tools' ? r.items : r.kind === 'item' ? [r.item] : []))
    const times = items.map((i: ConversationItem) => timeOf(i.at)).filter((d): d is Date => !!d)
    return times.length ? [times[0]!, times[times.length - 1]!] : undefined
  }
  if (row.kind !== 'tools') {
    const at = timeOf(row.item.at)
    return at && [at, at]
  }
  const times = row.items.map((i: ConversationItem) => timeOf(i.at)).filter((d): d is Date => !!d)
  return times.length ? [times[0], times[times.length - 1]] : undefined
}

/** What goes before a row: a new day ("Yesterday · 21:14", the day's first time), or a quiet time after a
 *  pause of more than `GAP_MS`. A row without a time gets none and does not break the count: the time
 *  before it carries on. `at`: the time it stands for (its row's first), whole when the mark is opened. */
export type Mark = { kind: 'day' | 'gap'; label: string; at: string }
export function timeMarks(rows: Row[], now: Date): (Mark | undefined)[] {
  let last: Date | undefined
  return rows.map((row) => {
    const times = span(row)
    if (!times) return undefined
    const [start, end] = times
    const before = last
    last = end
    if (!before || dayStart(before) !== dayStart(start))
      return { kind: 'day', label: `${dayLabel(start, now)} · ${clock(start)}`, at: start.toISOString() }
    if (start.getTime() - before.getTime() > GAP_MS) return { kind: 'gap', label: clock(start), at: start.toISOString() }
    return undefined
  })
}
