import { describe, expect, it } from 'vitest'
import type { Session } from '@/lib/api/types'
import { STANDING_LABEL, standingOf } from './facets'

const session = (over: Partial<Session> = {}) => ({ id: 's', name: 's', state: 'busy', hidden: false, offline: false, ...over }) as Session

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
