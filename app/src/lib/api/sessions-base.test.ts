import { readFileSync } from 'node:fs'
import { describe, expect, it, vi } from 'vitest'
import { applyChanges, SessionsBase, type SessionsChanges } from './sessions-base'
import type { Session } from './types'

const session = (id: string, name = id) => ({ id, name }) as unknown as Session
const changes = (given: Partial<SessionsChanges>): SessionsChanges => ({ base: 1, seq: 2, changed: [], removed: [], order: null, ...given })
const ids = (list: Session[] | null) => list?.map((s) => s.id)

describe('applyChanges', () => {
  it('makes the lists the daemon says its changes make', () => {
    // Written by the daemon's own test (`daemon/tests/test_session_frames.py`); vitest runs in app/.
    const cases = JSON.parse(readFileSync('../daemon/tests/session_changes.json', 'utf8')) as {
      first: Session[]
      steps: { frame: SessionsChanges; list: Session[] }[]
    }
    expect(cases.steps.length).toBeGreaterThan(20)
    let held = cases.first
    for (const { frame, list } of cases.steps) {
      held = applyChanges(held, frame)!
      expect(held).toEqual(list)
    }
  })

  it('keeps a session that did not change the same object', () => {
    const base = [session('a'), session('b')]
    const made = applyChanges(base, changes({ changed: [session('b', 'new')], order: ['b', 'a'] }))!
    expect(made.map((s) => s.name)).toEqual(['new', 'a'])
    expect(made[1]).toBe(base[0])
  })

  it('makes nothing of changes that do not fit', () => {
    const base = [session('a'), session('b')]
    for (const frame of [
      { removed: ['gone'] },
      { removed: ['a', 'a'] },
      { changed: [session('c'), session('c')] },
      { order: ['a'] },
      { order: ['a', 'a'] },
      { order: ['a', 'gone'] },
      { removed: ['a'], order: ['a', 'b'] },
    ])
      expect(applyChanges(base, changes(frame))).toBeNull()
    expect(applyChanges([session('a'), session('a')], changes({}))).toBeNull()
  })
})

describe('SessionsBase', () => {
  const whole = (seq: number | undefined, ...sessions: Session[]) => ({ type: 'sessions', sessions, seq }) as const

  it('builds on the list held, whichever number the next has', () => {
    const base = new SessionsBase()
    const show = vi.fn()
    base.whole(whole(7, session('a')))
    expect(base.take(changes({ base: 7, seq: 3, changed: [session('b')] }), show)).toBe('shown') // a name, not an order
    expect(base.take(changes({ base: 3, seq: 9 }), show)).toBe('shown') // nothing changed: shown all the same
    expect(show.mock.calls.map(([list]) => ids(list as Session[]))).toEqual([
      ['a', 'b'],
      ['a', 'b'],
    ])
  })

  it('asks once for a whole list when changes do not fit, and takes none until it comes', () => {
    const base = new SessionsBase()
    const show = vi.fn()
    base.whole(whole(1, session('a')))
    expect(base.take(changes({ base: 2, seq: 3 }), show)).toBe('resync')
    expect(base.take(changes({ base: 1, seq: 2 }), show)).toBe('ignored')
    expect(show).not.toHaveBeenCalled()
    base.whole(whole(4, session('a')))
    expect(base.take(changes({ base: 4, seq: 5 }), show)).toBe('shown')
  })

  it('keeps nothing of a list that could not be shown', () => {
    const base = new SessionsBase()
    base.whole(whole(1, session('a')))
    const fails = () => {
      throw new Error('no')
    }
    expect(base.take(changes({}), fails)).toBe('resync')
    base.whole(whole(2, session('a')))
    expect(base.take(changes({ base: 2, seq: 3 }), () => {})).toBe('shown')
  })

  it('builds on nothing after a list without a number, or a new connection', () => {
    const base = new SessionsBase()
    base.whole(whole(1, session('a')))
    base.whole(whole(undefined, session('a'))) // an older daemon's
    expect(base.take(changes({}), () => {})).toBe('resync')
    base.whole(whole(1, session('a')))
    base.clear()
    expect(base.take(changes({}), () => {})).toBe('resync')
  })

  it('gives up on changes after two that did not fit within a minute', () => {
    const base = new SessionsBase()
    expect([0, 1_000, 2_000].map((at) => base.again(at))).toEqual([true, true, false])
    const later = new SessionsBase()
    expect([0, 1_000, 60_000].map((at) => later.again(at))).toEqual([true, true, true])
  })
})
