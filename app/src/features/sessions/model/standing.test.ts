import { describe, expect, it } from 'vitest'
import { demoSession } from '@/demo/scenes/session'
import type { Session } from '@/lib/api/types'
import { STANDING_LABEL, standingOf } from './facets'

/** A whole session, as a daemon lists it (the demo's typed builder), with the fields under test changed. */
const session = (over: Partial<Session> = {}) => demoSession({ id: 's', name: 's', cwd: '/home/dev/code/s', state: 'busy', ...over })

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
    expect(Object.values(STANDING_LABEL)).toEqual(['Interrupted', 'Archived', 'Offline'])
  })
})
