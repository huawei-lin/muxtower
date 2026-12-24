import { describe, expect, it } from 'vitest'
import type { Session } from '@/lib/api/types'
import { headerTags, modelInUse, sessionDetails } from './details'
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
  it('say the model it works with now, not the one it was started with', () => {
    const switched = session({ model: 'model-a', effort: 'low', in_use: { model: 'model-b', effort: 'high' } })
    const said = (s: Session, label: string) => sessionDetails(s).find((r) => r.label === label)?.value
    expect([said(switched, 'Model'), said(switched, 'Effort')]).toEqual(['model-b', 'high'])
    const none = session({ model: 'model-a', effort: 'low', in_use: { model: 'model-b', effort: null } })
    expect(said(none, 'Effort')).toBeUndefined() // the model it left had one: never said of this one
    const older = session({ model: 'model-a', effort: 'low' }) // a machine that does not say
    expect([said(older, 'Model'), said(older, 'Effort')]).toEqual(['model-a', 'low'])
  })
})

describe('the model in use', () => {
  it('is its name and its effort, the effort the part cut last', () => {
    expect(modelInUse(session({ in_use: { model: 'model-b', effort: 'xhigh' } }))).toEqual({
      head: 'model-b',
      tail: '\u00a0· xhigh',
      text: 'model-b\u00a0· xhigh',
      title: 'Model: model-b, effort: xhigh',
    })
  })
  it('is the name alone without an effort, and nothing when not known', () => {
    expect(modelInUse(session({ in_use: { model: 'model-b', effort: null } }))).toMatchObject({
      head: '',
      text: 'model-b',
      title: 'Model: model-b',
    })
    expect(modelInUse(session({ in_use: null }))).toBeNull()
    expect(modelInUse(session({ model: 'model-a' }))).toBeNull()
  })
})
