import { expect, it } from 'vitest'
import { caughtUp, mergeItems } from './conversation'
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

it('reads the latest again in place of what lay before a gap, keeping unchanged items and newer ones', () => {
  const shown = [item(16), item(32), item(48)]
  // Overlapping: nothing between is missing; 48 stays the same object (its row is not drawn again).
  const overlap = caughtUp(shown, [item(32, 'done'), item(48)])
  expect(overlap.map((i) => [i.seq, i.status])).toEqual([
    [32, 'done'],
    [48, null],
  ])
  expect(overlap[1]).toBe(shown[2])
  // A gap: what lay before it goes (it would look as if nothing happened between).
  expect(caughtUp(shown, [item(9000), item(9016)]).map((i) => i.seq)).toEqual([9000, 9016])
  // The stream brought a newer one while the read was on its way: kept.
  expect(caughtUp([...shown, item(64)], [item(32), item(48)]).map((i) => i.seq)).toEqual([32, 48, 64])
  expect(caughtUp(undefined, [item(16)]).map((i) => i.seq)).toEqual([16])
  expect(caughtUp(shown, [])).toBe(shown)
})
