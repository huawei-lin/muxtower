import { beforeEach, describe, expect, it } from 'vitest'
import { closeTabInList, makeSessionTab, openTabInList, reorderTabList, sanitizeTabs, syncTabNames } from './tabs'
import { useSessionTabs } from '../tabs-store'

describe('session tabs model', () => {
  const a = makeSessionTab('d1', 's1', 'Alpha')
  const b = makeSessionTab('d1', 's2', 'Beta')
  const c = makeSessionTab('d2', 's3', 'Gamma')

  it('opens the first tab when the list is empty', () => {
    expect(openTabInList([], a, { mode: 'replace' })).toEqual([a])
    expect(openTabInList([], a, { mode: 'new' })).toEqual([a])
  })

  it('replaces the active tab in place on normal navigation', () => {
    const next = openTabInList([a, b], c, { mode: 'replace', activeKey: a.key })
    expect(next).toEqual([c, b])
  })

  it('replaces the last tab when replacing without a matching activeKey, never growing the list', () => {
    expect(openTabInList([a, b], c, { mode: 'replace' })).toEqual([a, c])
    expect(openTabInList([a, b], c, { mode: 'replace', activeKey: 'd9/missing' })).toEqual([a, c])
  })

  it('appends on explicit new-tab mode without clobbering the active tab', () => {
    expect(openTabInList([a], b, { mode: 'new', activeKey: a.key })).toEqual([a, b])
  })

  it('never duplicates an already-open tab and refreshes its cached name', () => {
    const same = openTabInList([a, b], makeSessionTab('d1', 's2', 'Beta'), { mode: 'new', activeKey: a.key })
    expect(same).toEqual([a, b])

    const renamed = openTabInList([a, b], makeSessionTab('d1', 's2', 'Beta 2'), { mode: 'replace', activeKey: a.key })
    expect(renamed).toEqual([a, { ...b, name: 'Beta 2' }])
  })

  it('closes inactive tabs without changing active selection', () => {
    const res = closeTabInList([a, b, c], b.key, a.key)
    expect(res).toEqual({ tabs: [a, c], closedActive: false, next: null })
  })

  it('picks the next tab when closing an active tab, falling back to previous or null', () => {
    expect(closeTabInList([a, b, c], b.key, b.key)).toEqual({ tabs: [a, c], closedActive: true, next: c })
    expect(closeTabInList([a, b, c], c.key, c.key)).toEqual({ tabs: [a, b], closedActive: true, next: b })
    expect(closeTabInList([a], a.key, a.key)).toEqual({ tabs: [], closedActive: true, next: null })
  })

  it('reorders tabs and returns the same reference when unchanged', () => {
    const list = [a, b, c]
    expect(reorderTabList(list, a.key, c.key)).toEqual([b, c, a])
    expect(reorderTabList(list, c.key, a.key)).toEqual([c, a, b])
    expect(reorderTabList(list, a.key, a.key)).toBe(list)
    expect(reorderTabList(list, 'missing', a.key)).toBe(list)
  })

  it('syncs cached names without allocating when unchanged', () => {
    const list = [a, b]
    expect(syncTabNames(list, new Map([[a.key, 'Alpha']]))).toBe(list)
    expect(syncTabNames(list, new Map([[b.key, 'Beta Renamed']]))).toEqual([a, { ...b, name: 'Beta Renamed' }])
  })

  it('sanitizes persisted tab lists by dropping malformed and duplicate items', () => {
    expect(
      sanitizeTabs([
        null,
        { daemonId: '', sessionId: 's1' },
        { daemonId: 'd1', sessionId: 's1', name: 'One' },
        { daemonId: 'd1', sessionId: 's1', name: 'Duplicate' },
        { daemonId: 'd2', sessionId: 's2' },
      ]),
    ).toEqual([makeSessionTab('d1', 's1', 'One'), makeSessionTab('d2', 's2')])
  })
})

describe('useSessionTabs store', () => {
  beforeEach(() => {
    localStorage.clear()
    useSessionTabs.setState({ enabled: true, tabs: [], activeKey: null })
  })

  it('defaults to enabled and persists enabled state and open tabs', () => {
    expect(useSessionTabs.getState().enabled).toBe(true)
    const a = makeSessionTab('d1', 's1', 'Claude task')
    const b = makeSessionTab('d1', 's2', 'Codex task')
    useSessionTabs.getState().openTab(a, { mode: 'new' })
    useSessionTabs.getState().openTab(b, { mode: 'new' })
    useSessionTabs.getState().setEnabled(false)

    const stored = JSON.parse(localStorage.getItem('muxtower.session-tabs') ?? '{}') as {
      state?: { enabled?: boolean; tabs?: unknown[] }
    }
    expect(stored.state?.enabled).toBe(false)
    expect(stored.state?.tabs).toEqual([a, b])
  })
})
