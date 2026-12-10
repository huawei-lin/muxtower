import { describe, expect, it } from 'vitest'
import { linesOf, nextRows, SLACK, type RowState } from './composer-rows'

const one: RowState = { rows: 'one', wrappedAt: 0 }

describe('nextRows', () => {
  it('stays one row while the text takes one line', () => {
    expect(nextRows(one, 1, 30)).toBe(one)
  })

  it('goes to two rows at a second line, remembering the length there', () => {
    expect(nextRows(one, 2, 31)).toEqual({ rows: 'two', wrappedAt: 31 })
  })

  it('stays two rows one character shorter, though the text fits one line at the wider width', () => {
    const two = nextRows(one, 2, 31)
    expect(nextRows(two, 1, 30)).toBe(two)
  })

  it(`goes back to one row ${SLACK} characters shorter than where it wrapped`, () => {
    const two = nextRows(one, 2, 31)
    expect(nextRows(two, 1, 31 - SLACK + 1)).toBe(two)
    expect(nextRows(two, 1, 31 - SLACK)).toEqual({ rows: 'one', wrappedAt: 31 })
  })

  it('stays two rows while the text still takes two lines, however short', () => {
    const two = nextRows(one, 2, 31)
    expect(nextRows(two, 2, 10)).toBe(two)
  })

  it('goes back to one row once empty (a send clears it)', () => {
    expect(nextRows({ rows: 'two', wrappedAt: 1 }, 1, 0)).toEqual({ rows: 'one', wrappedAt: 1 })
    expect(nextRows({ rows: 'two', wrappedAt: 80 }, 1, 0).rows).toBe('one')
  })

  // A model of the box: in one row the text has the room beside the controls, in two the full width. Each
  // change of rows changes the width, so it is measured again (as the layout effect does on `rows`).
  const settle = (state: RowState, length: number, width: { one: number; two: number }) => {
    const seen: RowState['rows'][] = [state.rows]
    for (let i = 0; i < 6; i++) {
      const lines = length === 0 ? 1 : Math.ceil(length / width[state.rows])
      state = nextRows(state, lines, length)
      seen.push(state.rows)
    }
    return { state, seen }
  }
  const switches = (seen: RowState['rows'][]) => seen.filter((rows, i) => i > 0 && rows !== seen[i - 1]).length

  it('never cycles one → two → one for the same length, at any width, typing or deleting', () => {
    for (const width of [
      { one: 24, two: 40 },
      { one: 30, two: 34 },
      { one: 38, two: 40 },
    ]) {
      let state = one
      for (let length = 0; length <= 120; length++) {
        const { state: next, seen } = settle(state, length, width)
        expect(switches(seen), `typing, length ${length}`).toBeLessThanOrEqual(1)
        state = next
      }
      for (let length = 120; length >= 0; length--) {
        const { state: next, seen } = settle(state, length, width)
        expect(switches(seen), `deleting, length ${length}`).toBeLessThanOrEqual(1)
        state = next
      }
      expect(state.rows).toBe('one')
    }
  })

  it('never cycles when the width narrows so that one row wraps again', () => {
    // Back to one row at a wide width, then the screen turns: the same text no longer fits one row.
    let state = settle(one, 40, { one: 36, two: 60 }).state
    state = settle(state, 30, { one: 36, two: 60 }).state
    expect(state.rows).toBe('one')
    const { state: after, seen } = settle(state, 30, { one: 20, two: 34 })
    expect(after.rows).toBe('two')
    expect(switches(seen)).toBe(1)
  })
})

describe('linesOf', () => {
  it('counts an empty field as one line, whatever its placeholder', () => {
    const el = document.createElement('textarea')
    el.placeholder = 'Message the agent'
    expect(linesOf(el)).toBe(1)
  })
})
