import { readdirSync, readFileSync } from 'node:fs'
import { join, resolve } from 'node:path'
import { expect, it } from 'vitest'
import { SOURCE_LABELS } from '../components/source-icon'
import { DEFAULT_GROUP, GROUPINGS, GROUP_LABEL, GROUP_OPTIONS, groupOf } from './query'

it('project is the default, and first in the menu', () => {
  expect(DEFAULT_GROUP).toBe('project')
  expect(GROUP_OPTIONS[0]!.key).toBe('project')
})

it('every grouping has a label and one line saying what it does; keys and aliases are unique', () => {
  for (const o of GROUP_OPTIONS) {
    expect(o.label.trim(), o.key).not.toBe('')
    expect(o.detail.trim(), o.key).not.toBe('')
    expect(o.detail, o.key).not.toContain('\n')
  }
  const names = GROUP_OPTIONS.flatMap((o) => [o.key, ...(o.aliases ?? [])])
  expect(new Set(names).size).toBe(names.length)
  expect(GROUPINGS).toEqual(GROUP_OPTIONS.map((o) => o.key))
  expect(GROUP_LABEL.device).toBe('Machine')
  expect(GROUP_LABEL.none).toBe('No grouping')
})

it('groupOf takes a key or an alias, and nothing else', () => {
  for (const o of GROUP_OPTIONS) {
    expect(groupOf(o.key)).toBe(o.key)
    for (const alias of o.aliases ?? []) expect(groupOf(alias)).toBe(o.key)
  }
  expect(groupOf('folder')).toBe('device')
  expect(groupOf('Project')).toBeUndefined()
  expect(groupOf('')).toBeUndefined()
  expect(groupOf(null)).toBeUndefined()
  expect(groupOf({ key: 'project' })).toBeUndefined()
})

it('the descriptions name no source kind, no runtime and no role: those come from registries and the owner', () => {
  // The runtimes muxtower ships (the daemon's runtime files: what `runtime_label` says), each file's top-level label.
  const dir = resolve(process.cwd(), '../daemon/src/muxtower/runtimes/defaults') // vitest runs in app/
  const runtimes = readdirSync(dir)
    .filter((f) => f.endsWith('.toml'))
    .map((f) => /^label = "([^"]+)"/m.exec(readFileSync(join(dir, f), 'utf8').split(/^\[/m)[0]!)?.[1])
    .filter((label): label is string => !!label)
  expect(runtimes).toContain('Claude Code') // the runtime files were read
  const names = [...SOURCE_LABELS, ...runtimes]
  for (const o of GROUP_OPTIONS) {
    for (const name of names) expect(o.detail.toLowerCase(), `${o.key}: ${name}`).not.toContain(name.toLowerCase())
    expect(o.detail, o.key).not.toMatch(/Remote Control|tmux|\bPM\b|\blead\b/)
  }
})
