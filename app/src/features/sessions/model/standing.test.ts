import { describe, expect, it } from 'vitest'
import type { Session } from '@/lib/api/types'
import { wholeSession } from '@/fixtures/session'
import { STANDING_LABEL, placeOf, standingOf } from './facets'

/** A whole session, as a daemon lists it, with the fields under test changed. */
const session = (over: Partial<Session> = {}) => wholeSession({ id: 's', name: 's', cwd: '/home/dev/code/s', state: 'busy', ...over })

describe('placeOf', () => {
  it('is what the daemon says, over the marks it was made from', () => {
    const at = '2026-11-01T08:00:00Z'
    expect(placeOf(session({ archived_at: at, listing: 'listed' }))).toBe('listed')
    expect(placeOf(session({ hidden: true, listing: 'archived' }))).toBe('archived')
    expect(placeOf(session({ listing: 'archived', interrupted_at: at }))).toBe('interrupted')
  })

  it('is worked out for an older hub, which does not say', () => {
    const older = (over: Partial<Session>) => ({ ...session(over), listing: undefined }) as unknown as Session
    expect(placeOf(older({ archived_at: '2026-11-01T08:00:00Z', hidden: true }))).toBe('archived')
    expect(placeOf(older({ hidden: true }))).toBe('hidden')
    expect(placeOf(older({}))).toBe('listed')
  })
})

describe('standingOf', () => {
  it('is null for a session its state says all about, hidden or not', () => {
    expect(standingOf(session())).toBeNull()
    expect(standingOf(session({ hidden: true }))).toBeNull()
  })

  it('follows its place first: interrupted over archived, archived over offline', () => {
    const at = '2026-11-01T08:00:00Z'
    expect(standingOf(session({ interrupted_at: at, archived_at: at, offline: true }))).toBe('interrupted')
    expect(standingOf(session({ archived_at: at, offline: true }))).toBe('archived')
    expect(standingOf(session({ offline: true }))).toBe('offline')
  })

  it('has a label for each', () => {
    expect(Object.values(STANDING_LABEL)).toEqual(['Sleeping', 'Interrupted', 'Archived', 'Offline'])
  })
})
