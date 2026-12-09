import { describe, expect, it } from 'vitest'
import { distanceFromEnd, pruneMeasured, rowsAround, unreportedMove } from './row-anchor'

describe('unreportedMove', () => {
  it('is nothing before the virtualiser knows a position, or where it knows it', () => {
    expect(unreportedMove(null, { top: 500, end: 900 })).toBe(0)
    expect(unreportedMove({ top: 500, end: 900 }, { top: 500, end: 1000 })).toBe(0)
  })

  it('is the reader’s move, up or down, and a write to the end made without it', () => {
    expect(unreportedMove({ top: 890, end: 900 }, { top: 880, end: 900 })).toBe(-10)
    expect(unreportedMove({ top: 500, end: 900 }, { top: 700, end: 900 })).toBe(200)
    expect(unreportedMove({ top: 900, end: 900 }, { top: 1000, end: 1000 })).toBe(100)
  })

  it('is not the browser clamping the position to an end that came up', () => {
    expect(unreportedMove({ top: 900, end: 900 }, { top: 870, end: 870 })).toBe(0)
    expect(unreportedMove({ top: 900, end: 900 }, { top: 869.5, end: 870 })).toBe(0)
  })

  it('once told, a move is not counted again', () => {
    // The reader scrolls 10 px up; the virtualiser is told it (after scrolling stops, with no event).
    const told = { top: 890, end: 900 }
    expect(unreportedMove(told, { top: 890, end: 900 })).toBe(0)
  })
})

describe('distanceFromEnd', () => {
  it('is the gap to the end', () => {
    expect(distanceFromEnd(null, { top: 880, end: 900 })).toBe(20)
    expect(distanceFromEnd({ top: 900, end: 900 }, { top: 890, end: 900 })).toBe(10)
  })

  it('does not count content grown at the end before the scroll was read as the reader moving away', () => {
    // At the end (900); 100 px arrive, then the reader scrolls 10 px up against the end they saw.
    expect(distanceFromEnd({ top: 900, end: 900 }, { top: 890, end: 1000 })).toBe(10)
  })
})

describe('rowsAround', () => {
  const sizes = (h: number) => () => h
  it('covers a view each way from the row, then the overscan', () => {
    // 100 px rows + 12 px gaps, a 600 px view: 6 rows (672 px) cover it each way.
    expect(rowsAround({ index: 200, count: 400, sizeOf: sizes(100), view: 600 })).toEqual([194, 206])
    expect(rowsAround({ index: 200, count: 400, sizeOf: sizes(100), view: 600, overscan: 8 })).toEqual([186, 214])
  })

  it('stops at the list’s edges', () => {
    expect(rowsAround({ index: 2, count: 400, sizeOf: sizes(100), view: 600, overscan: 8 })).toEqual([0, 16])
    expect(rowsAround({ index: 399, count: 400, sizeOf: sizes(100), view: 600, overscan: 8 })).toEqual([385, 399])
  })

  it('reaches further across short rows, less across a tall one', () => {
    const sizeOf = (i: number) => (i === 199 ? 2000 : 20)
    const [first, last] = rowsAround({ index: 200, count: 400, sizeOf, view: 600 })
    expect(first).toBe(199)
    expect(last).toBe(200 + Math.ceil(600 / 32))
  })
})

describe('pruneMeasured', () => {
  const keyOf = (i: number) => `k${i}`
  it('keeps the set while it is at most twice the rows', () => {
    const measured = new Set(['k0', 'k1', 'gone0', 'gone1'])
    expect(pruneMeasured(measured, 2, keyOf)).toBe(measured)
  })

  it('past that, keeps only the current rows that were measured', () => {
    const measured = new Set(['k0', 'k2', 'gone0', 'gone1', 'gone2'])
    expect([...pruneMeasured(measured, 2, keyOf)]).toEqual(['k0'])
  })
})
