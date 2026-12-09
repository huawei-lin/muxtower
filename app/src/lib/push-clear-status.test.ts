import { expect, it } from 'vitest'
import type { PushLogRecord } from './push-log'
import { agoText, failedTags, FAILURE_WINDOW_MS, pushClearStatus, pushClearText } from './push-clear-status'

const NOW = Date.parse('2026-12-01T12:00:00Z')
const MIN = 60_000

function rec(fields: Partial<PushLogRecord> & Pick<PushLogRecord, 'event'>, minutesAgo = 10): PushLogRecord {
  return {
    at: NOW - minutesAgo * MIN,
    kind: null, ref: null, scope: 'd1', origin: 'app.example', version: '0.0.0', session: null, tag: null,
    asked: [], present: [], replaced: [], closed: [], held: [], keepOne: false,
    ...fields,
  } // prettier-ignore
}
const listed = (...tags: string[]) => tags.map((tag) => ({ tag, at: NOW - 60 * MIN }))

it('has nothing to say without a log', () => {
  const status = pushClearStatus([], NOW)
  expect(status).toEqual({ kind: 'none' })
  expect(pushClearText(status, NOW)).toBe('Notifications: none on this device yet')
})

it('says nothing was there to clear yet while pushes only showed', () => {
  const status = pushClearStatus([rec({ event: 'show', tag: 'd1:s1', present: listed('d1:s1') })], NOW)
  expect(status).toEqual({ kind: 'idle' })
  expect(pushClearText(status, NOW)).toBe('Notifications: none to clear on this device yet')
})

it('says clearing works when what it was asked to clear went', () => {
  const log = [
    rec({ event: 'show', tag: 'd1:s1', present: listed('d1:s1') }, 20),
    rec({ event: 'clear', asked: ['d1:s1'], present: listed('d1:s1'), replaced: ['d1:s1'], closed: ['d1:s1'] }, 3),
    rec({ event: 'show', tag: 'd1:s2', present: listed('d1:s2') }, 1),
  ]
  const status = pushClearStatus(log, NOW)
  expect(status).toEqual({ kind: 'working', lastClearedAt: NOW - 3 * MIN })
  expect(pushClearText(status, NOW)).toBe('Notifications: clearing works (last cleared 3 min ago)')
})

it('counts a tag on screen that was neither replaced nor closed', () => {
  const log = [rec({ event: 'clear', asked: ['d1:s1', 'd1:s2'], present: listed('d1:s1', 'd1:s2'), closed: ['d1:s2'] }, 5)]
  expect(failedTags(log, 0)).toEqual(['d1:s1'])
  const status = pushClearStatus(log, NOW)
  expect(status).toEqual({ kind: 'failing', count: 1, lastAt: NOW - 5 * MIN })
  expect(pushClearText(status, NOW)).toBe('1 notification could not be cleared (last 5 min ago). Details below.')
})

it('counts a closed tag that the next clear still lists', () => {
  const log = [
    rec(
      {
        event: 'sweep',
        asked: ['d1:s1', 'd1:s2'],
        present: listed('d1:s1', 'd1:s2'),
        replaced: ['d1:s1', 'd1:s2'],
        closed: ['d1:s1', 'd1:s2'],
      },
      8,
    ),
    rec({ event: 'clear', asked: [], present: listed('d1:s1', 'd1:s2') }, 2),
  ]
  expect(failedTags(log, 0)).toEqual(['d1:s1', 'd1:s2'])
  expect(pushClearText(pushClearStatus(log, NOW), NOW)).toBe('2 notifications could not be cleared (last 8 min ago). Details below.')
})

it('does not count a tag shown again before it is listed again', () => {
  const log = [
    rec({ event: 'clear', asked: ['d1:s1'], present: listed('d1:s1'), replaced: ['d1:s1'], closed: ['d1:s1'] }, 8),
    rec({ event: 'show', tag: 'd1:s1', present: listed('d1:s1') }, 4),
    rec({ event: 'clear', asked: [], present: listed('d1:s1') }, 2),
  ]
  expect(pushClearStatus(log, NOW)).toEqual({ kind: 'working', lastClearedAt: NOW - 8 * MIN })
})

it('does not count a tag held on purpose (one stays on screen), nor one that was not on screen', () => {
  const log = [
    rec({ event: 'clear', asked: ['d1:s1', 'd1:gone'], present: listed('d1:s1'), replaced: ['d1:s1'], held: ['d1:s1'], keepOne: true }, 6),
    rec({ event: 'clear', asked: [], present: listed('d1:s1') }, 1),
  ]
  expect(failedTags(log, 0)).toEqual([])
  expect(pushClearStatus(log, NOW).kind).toBe('working')
})

it('forgets failures older than a day', () => {
  const old = FAILURE_WINDOW_MS / MIN + 5
  const log = [
    rec({ event: 'clear', asked: ['d1:s1'], present: listed('d1:s1') }, old),
    rec({ event: 'clear', asked: ['d1:s2'], present: listed('d1:s2'), replaced: ['d1:s2'], closed: ['d1:s2'] }, 30),
  ]
  expect(pushClearStatus(log, NOW)).toEqual({ kind: 'working', lastClearedAt: NOW - 30 * MIN })
})

it('counts a notification that stayed through several clears once', () => {
  const stuck = { asked: ['d1:s1'], present: listed('d1:s1') }
  const log = Array.from({ length: 12 }, (_, i) => rec({ event: 'clear', ...stuck }, 60 - i))
  expect(pushClearStatus(log, NOW)).toEqual({ kind: 'failing', count: 1, lastAt: NOW - 49 * MIN })
  expect(pushClearText(pushClearStatus(log, NOW), NOW)).toMatch(/^1 notification could not be cleared/)
})

it('compares a clear only with the next clear of the same daemon', () => {
  const closed = { asked: ['d1:s1'], present: listed('d1:s1'), replaced: ['d1:s1'], closed: ['d1:s1'] }
  const log = [
    rec({ event: 'clear', scope: 'd1', ...closed }, 9),
    // Another daemon's registration, sharing the ring: lists only its own.
    rec({ event: 'clear', scope: 'd2', ref: 'd2', asked: [], present: listed('d2:s9') }, 6),
    rec({ event: 'sweep', scope: 'd1', asked: [], present: listed('d1:s1') }, 3),
  ]
  expect(failedTags(log, 0)).toEqual(['d1:s1'])
  expect(pushClearStatus(log, NOW).kind).toBe('failing')
})

it('passes over a notification sent after the clear, as the worker does', () => {
  const log = [rec({ event: 'clear', sentAt: 1000, asked: ['d1:s1'], present: [{ tag: 'd1:s1', at: NOW - 6 * MIN, sentAt: 1001 }] }, 5)]
  expect(failedTags(log, 0)).toEqual([])
  expect(pushClearStatus(log, NOW).kind).toBe('idle')
})

it('takes a tag listed again with a later sentAt as shown again, but the clear’s own quiet notice as stuck', () => {
  const closed = {
    sentAt: 1000,
    asked: ['d1:s1'],
    present: [{ tag: 'd1:s1', at: NOW - 20 * MIN, sentAt: 900 }],
    replaced: ['d1:s1'],
    closed: ['d1:s1'],
  }
  const again = [
    rec({ event: 'clear', ...closed }, 8),
    rec({ event: 'clear', sentAt: 1200, asked: [], present: [{ tag: 'd1:s1', at: NOW - 4 * MIN, sentAt: 1100 }] }, 2),
  ]
  expect(failedTags(again, 0)).toEqual([])
  const notice = [
    rec({ event: 'clear', ...closed }, 8),
    rec({ event: 'clear', sentAt: 1200, asked: [], present: [{ tag: 'd1:s1', at: NOW - 8 * MIN, sentAt: 1000 }] }, 2),
  ]
  expect(failedTags(notice, 0)).toEqual(['d1:s1'])
})

it('reads records kept before sentAt was, by when each was shown', () => {
  const closed = { asked: ['d1:s1'], present: [{ tag: 'd1:s1', at: NOW - 30 * MIN }], replaced: ['d1:s1'], closed: ['d1:s1'] }
  const old = (r: PushLogRecord) => {
    const { sentAt: _, ...rest } = r
    return rest as PushLogRecord
  }
  const shownAgain = [
    old(rec({ event: 'clear', ...closed }, 8)),
    old(rec({ event: 'clear', present: [{ tag: 'd1:s1', at: NOW - 4 * MIN }] }, 2)),
  ]
  expect(failedTags(shownAgain, 0)).toEqual([])
  const stayed = [
    old(rec({ event: 'clear', ...closed }, 8)),
    old(rec({ event: 'clear', present: [{ tag: 'd1:s1', at: NOW - 30 * MIN }] }, 2)),
  ]
  expect(failedTags(stayed, 0)).toEqual(['d1:s1'])
})

it('says how long ago in plain words', () => {
  expect(agoText(NOW - 10_000, NOW)).toBe('just now')
  expect(agoText(NOW - 59 * MIN, NOW)).toBe('59 min ago')
  expect(agoText(NOW - 125 * MIN, NOW)).toBe('2 h ago')
  expect(agoText(NOW - 49 * 60 * MIN, NOW)).toBe('2 days ago')
})
