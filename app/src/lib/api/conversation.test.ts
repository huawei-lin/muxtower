import { expect, it } from 'vitest'
import { caughtUp, mergeItems, otherThread, startedOver } from './conversation'
import type { ConversationItem } from './types'

const item = (seq: number, status?: ConversationItem['status']): ConversationItem => ({ seq, kind: 'tool', status: status ?? null })

it('appends new items and replaces changed ones in order', () => {
  const merged = mergeItems([item(16, 'running'), item(32)], [item(16, 'done'), item(48)])
  expect(merged.map((i) => [i.seq, i.status])).toEqual([
    [16, 'done'],
    [32, null],
    [48, null],
  ])
})

it('reads the latest again in place of what lay before a gap, keeping newer ones', () => {
  const shown = [item(16), item(32), item(48)]
  // Overlapping: what was read is shown as read.
  const overlap = caughtUp(shown, [item(32, 'done'), item(48)])
  expect(overlap.map((i) => [i.seq, i.status])).toEqual([
    [32, 'done'],
    [48, null],
  ])
  // A gap: what lay before it goes (it would look as if nothing happened between).
  expect(caughtUp(shown, [item(9000), item(9016)]).map((i) => i.seq)).toEqual([9000, 9016])
  // The stream brought a newer one while the read was on its way: kept.
  expect(caughtUp([...shown, item(64)], [item(32), item(48)]).map((i) => i.seq)).toEqual([32, 48, 64])
  expect(caughtUp(undefined, [item(16)]).map((i) => i.seq)).toEqual([16])
  expect(caughtUp(shown, [])).toBe(shown)
})

it('tells a conversation started again (/clear) from new and changed items of the one shown', () => {
  const shown = [item(16), item(32), item(9000)]
  expect(startedOver(shown, [item(32, 'done'), item(9016)])).toBe(false) // changed, and new
  expect(startedOver(undefined, [item(16)])).toBe(false)
  expect(startedOver(shown, [item(48)])).toBe(true) // a new one, older than the newest: another conversation
  // By thread, when both name one: the seqs then say nothing.
  expect(startedOver(shown, [item(48)], 't1', 't1')).toBe(false)
  expect(startedOver(shown, [item(9016)], 't2', 't1')).toBe(true)
  expect(startedOver(shown, [item(48)], null, 't1')).toBe(true) // a daemon that names none: by the seqs
  expect(otherThread('a1', 'b2')).toBe(true)
  expect(otherThread('a1', 'a1') || otherThread(undefined, 'a1') || otherThread('a1', null)).toBe(false)
})
