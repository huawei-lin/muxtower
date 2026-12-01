import { describe, expect, it } from 'vitest'
import type { ConversationItem } from '@/lib/api/types'
import { conversationRows } from './rows'
import { GAP_MS, clock, dayLabel, fullTime, timeMarks, timeOf } from './times'

// Local times (this machine's zone, as the device's), so the tests hold in any zone.
const local = (y: number, mo: number, d: number, h = 12, mi = 0, s = 0) => new Date(y, mo - 1, d, h, mi, s)
const at = (d: Date) => d.toISOString()
let seq = 0
const item = (kind: ConversationItem['kind'], when?: Date, fields: Partial<ConversationItem> = {}): ConversationItem => ({
  seq: ++seq,
  kind,
  text: kind,
  at: when ? at(when) : null,
  ...fields,
})
const labels = (items: ConversationItem[], now: Date) => timeMarks(conversationRows(items), now).map((m) => m && `${m.kind} ${m.label}`)

describe('clock and days', () => {
  it('says a time in 24 h, as the plan-usage chip does', () => {
    expect(clock(local(2026, 12, 1, 9, 5))).toBe('09:05')
    expect(clock(local(2026, 12, 1, 21, 48))).toBe('21:48')
  })

  it('names today, yesterday, then the weekday and date, and the year only when not this one', () => {
    const now = local(2026, 12, 1, 0, 5) // just past midnight
    expect(dayLabel(local(2026, 12, 1, 0, 1), now)).toBe('Today')
    expect(dayLabel(local(2026, 11, 30, 23, 59), now)).toBe('Yesterday') // a minute before midnight
    expect(dayLabel(local(2026, 11, 27, 16, 2), now)).toBe('Fri, Nov 27')
    const newYear = local(2027, 1, 2, 10)
    expect(dayLabel(local(2026, 12, 31, 23, 30), newYear)).toBe('Thu, Dec 31, 2026')
    expect(dayLabel(local(2027, 1, 1, 8), newYear)).toBe('Yesterday') // across the year, still yesterday
  })

  it('gives the whole time, seconds and year, only from a time there is', () => {
    expect(fullTime(at(local(2026, 11, 27, 16, 2, 31)))).toBe('Fri, Nov 27, 2026, 16:02:31')
    expect(fullTime('not a time')).toBe('')
    expect(timeOf(null)).toBeUndefined()
    expect(timeOf('')).toBeUndefined()
  })
})

describe('timeMarks', () => {
  const now = local(2026, 12, 1, 10, 40)

  it('starts each day with its name and first time, and marks a pause longer than ten minutes', () => {
    const t = local(2026, 11, 30, 21, 14)
    const items = [
      item('prompt', t),
      item('reply', new Date(t.getTime() + 2 * 60_000)),
      item('prompt', new Date(t.getTime() + 2 * 60_000 + GAP_MS)), // exactly ten minutes: no mark
      item('reply', new Date(t.getTime() + 3 * 60_000 + GAP_MS)),
      item('prompt', new Date(t.getTime() + 34 * 60_000)), // 21:48
      item('prompt', local(2026, 12, 1, 9, 12)),
    ]
    expect(labels(items, now)).toEqual([
      'day Yesterday · 21:14',
      undefined,
      undefined,
      undefined,
      'gap 21:48',
      'day Today · 09:12',
    ])
  })

  it('marks a new day across midnight even after a short pause', () => {
    expect(labels([item('prompt', local(2026, 11, 30, 23, 58)), item('reply', local(2026, 12, 1, 0, 1))], now)).toEqual([
      'day Yesterday · 23:58',
      'day Today · 00:01',
    ])
  })

  it('gives nothing to items without a time, and counts the pause from the last time there was', () => {
    const items = [
      item('prompt', local(2026, 12, 1, 9, 0)),
      item('reply'), // a headless Codex item: no time
      item('prompt', local(2026, 12, 1, 9, 8)), // 8 min after 9:00: no pause, the item between does not reset it
      item('reply'),
      item('prompt', local(2026, 12, 1, 9, 30)),
    ]
    expect(labels(items, now)).toEqual(['day Today · 09:00', undefined, undefined, undefined, 'gap 09:30'])
    expect(labels([item('prompt'), item('reply')], now)).toEqual([undefined, undefined]) // no times: no marks
  })

  it('takes a run of tools from its first time to its last', () => {
    const items = [
      item('prompt', local(2026, 12, 1, 9, 0)),
      item('tool', local(2026, 12, 1, 9, 1), { tool_name: 'Bash' }),
      item('tool', local(2026, 12, 1, 9, 25), { tool_name: 'Bash' }), // the agent at work all along
      item('reply', local(2026, 12, 1, 9, 26)),
    ]
    expect(labels(items, now)).toEqual(['day Today · 09:00', undefined, undefined])
  })
})
