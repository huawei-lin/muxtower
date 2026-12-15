import { describe, expect, it } from 'vitest'
import type { Session } from '@/lib/api/types'
import { headerTags, sessionDetails } from './details'
import { deviceOf } from './facets'

const session = (over: Partial<Session> = {}) =>
  ({
    id: 'mac~abc',
    name: 's',
    runtime: 'claude-code',
    source: 'launched',
    machine: 'mac',
    node: 'mac',
    cwd: '/Users/me/workspace',
    ...over,
  }) as Session

describe('the details', () => {
  it('say where its agent works now, under the folder it started in', () => {
    const rows = sessionDetails(session({ working_dir: '/Users/me/workspace/launch-plan' }))
    const folder = rows.findIndex((r) => r.label === 'Folder')
    expect(rows[folder]).toMatchObject({ value: '~/workspace' })
    expect(rows[folder + 1]).toEqual({
      label: 'Working in',
      value: '~/workspace/launch-plan',
      code: true,
      copy: '/Users/me/workspace/launch-plan',
    })
  })
  it('leave it out while it works where it started', () => {
    expect(sessionDetails(session({ working_dir: null })).map((r) => r.label)).not.toContain('Working in')
  })
  it('show its machine by its label; the name stays what it is filtered and placed by', () => {
    const labelled = session({ machine_label: 'Lab' })
    expect(headerTags(labelled).find((t) => t.key === 'machine')?.text).toBe('Lab')
    expect(sessionDetails(labelled).find((r) => r.label === 'Machine')?.value).toBe('Lab')
    expect(deviceOf(labelled)).toBe('mac')
    expect(headerTags(session()).find((t) => t.key === 'machine')?.text).toBe('mac')
  })
})
