import { afterEach, expect, it } from 'vitest'
import { toQuery } from './model/search'
import { useListPrefs } from './store'

const keep = (group: unknown) => localStorage.setItem('muxtower.list', JSON.stringify({ state: { group, collapsed: ['x'] }, version: 1 }))
const kept = () => JSON.parse(localStorage.getItem('muxtower.list') ?? 'null')?.state.group

afterEach(() => localStorage.removeItem('muxtower.list'))

it('nothing chosen yet: no grouping is kept, and the list groups by project', async () => {
  await useListPrefs.persist.rehydrate()
  expect(useListPrefs.getState().group).toBeNull()
  expect(toQuery({}, useListPrefs.getState().group).group).toBe('project')
})

it('what a browser kept is read as it means and never rewritten: the old default, an older value, an unknown one', async () => {
  for (const [saved, group] of [
    ['status', 'status'],
    ['folder', 'device'],
    ['bogus', 'project'],
  ] as const) {
    keep(saved)
    await useListPrefs.persist.rehydrate()
    expect(toQuery({}, useListPrefs.getState().group).group, saved).toBe(group)
    expect(kept(), saved).toBe(saved)
  }
})

it('a pick replaces what was kept', async () => {
  keep('status')
  await useListPrefs.persist.rehydrate()
  useListPrefs.getState().setGroup('project')
  expect(kept()).toBe('project')
})
