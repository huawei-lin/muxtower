import { expect, it } from 'vitest'
import { countsOf, machineSessions } from './machine-sessions'

it('says the sessions not archived first, then the archived ones, left out when none', () => {
  expect(machineSessions(28, 204)).toBe('28 sessions · 204 archived')
  expect(machineSessions(3, 0)).toBe('3 sessions')
  expect(machineSessions(1, 1)).toBe('1 session · 1 archived')
  expect(machineSessions(0, 2)).toBe('0 sessions · 2 archived')
})

it('says an older daemon’s count as it is given, with no archived part', () => {
  expect(machineSessions(232)).toBe('232 sessions')
  expect(machineSessions(1, null)).toBe('1 session')
})

it('counts hidden and interrupted sessions with the others, archived apart, as the daemon lists them', () => {
  const at = '2026-01-02T03:04:05Z'
  expect(
    countsOf([
      { listing: 'listed' },
      { listing: 'hidden', hidden: true },
      { listing: 'archived', archived_at: at, hidden: true },
      { archived_at: at }, // a daemon that does not say `listing`: from its marks
      { hidden: true },
    ]),
  ).toEqual({ sessions: 3, archived: 2 })
})
