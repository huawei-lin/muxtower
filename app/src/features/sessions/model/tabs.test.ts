import { beforeEach, describe, expect, it } from 'vitest'
import {
  closeTabInList,
  makeSessionTab,
  openTabInList,
  parseSessionRoute,
  reorderTabList,
  sanitizeTabs,
  syncTabNames,
  togglePinTabInList,
} from './tabs'
import { openSessionTabForUrl, useSessionTabs } from '../tabs-store'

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

  it('appends a new tab instead of replacing when the active tab is pinned', () => {
    const pinnedA = { ...a, pinned: true }
    expect(openTabInList([pinnedA], b, { mode: 'replace', activeKey: a.key })).toEqual([pinnedA, b])
    expect(openTabInList([pinnedA, b], c, { mode: 'replace', activeKey: a.key })).toEqual([pinnedA, b, c])
    // Once on an unpinned tab, single-clicking replaces that unpinned tab while keeping pinned tabs intact
    expect(openTabInList([pinnedA, b], c, { mode: 'replace', activeKey: b.key })).toEqual([pinnedA, c])
  })

  it('toggles pin state cleanly and appends fallback when pinning a tab not yet listed', () => {
    const pinned = togglePinTabInList([a, b], a.key)
    expect(pinned).toEqual([{ ...a, pinned: true }, b])
    expect(togglePinTabInList(pinned, a.key)).toEqual([a, b])
    expect(togglePinTabInList([], a.key, a)).toEqual([{ ...a, pinned: true }])
  })

  it('sanitizes persisted tab lists by dropping malformed and duplicate items', () => {
    expect(
      sanitizeTabs([
        null,
        { daemonId: '', sessionId: 's1' },
        { daemonId: 'd1', sessionId: 's1', name: 'One', pinned: true },
        { daemonId: 'd1', sessionId: 's1', name: 'Duplicate' },
        { daemonId: 'd2', sessionId: 's2', pinned: 'yes' },
      ]),
    ).toEqual([{ ...makeSessionTab('d1', 's1', 'One'), pinned: true }, makeSessionTab('d2', 's2')])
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

  it('parses session routes across root, subpath, full URLs, and encoded IDs, rejecting non-session URLs', () => {
    expect(parseSessionRoute('/d/hub/s/build-node~5a6b')).toEqual({ daemonId: 'hub', sessionId: 'build-node~5a6b' })
    expect(parseSessionRoute('/d/hub/s/s1/')).toEqual({ daemonId: 'hub', sessionId: 's1' })
    expect(parseSessionRoute('/d/hub%201/s/my%20session?view=all#top')).toEqual({ daemonId: 'hub 1', sessionId: 'my session' })
    expect(parseSessionRoute('/app/d/hub/s/codex~1', '/app/')).toEqual({ daemonId: 'hub', sessionId: 'codex~1' })
    expect(parseSessionRoute('https://tower.example/app/d/hub/s/ag~2', '/app')).toEqual({ daemonId: 'hub', sessionId: 'ag~2' })
    expect(parseSessionRoute('/d/hub/s/s1', '/app/')).toBeNull()
    expect(parseSessionRoute('/inbox?item=12')).toBeNull()
    expect(parseSessionRoute('/settings/notifications?focus=notifications.plan_usage')).toBeNull()
    expect(parseSessionRoute('/')).toBeNull()
    expect(parseSessionRoute('/d/hub/s/s1/extra')).toBeNull()
    expect(parseSessionRoute('/d/hub/s/%E0%A4%A')).toBeNull()
  })

  it('opens a new tab or jumps to an existing tab for notification URLs without replacing the active tab', () => {
    const claude = makeSessionTab('hub', 'claude-1', 'Claude')
    const codex = { ...makeSessionTab('hub', 'codex-2', 'Codex'), pinned: true }
    useSessionTabs.setState({ enabled: true, tabs: [claude, codex], activeKey: claude.key })

    // Notification for an already-open tab switches to it while keeping order, name, and pin state intact.
    expect(openSessionTabForUrl('/d/hub/s/codex-2', true, '/')).toBe(true)
    expect(useSessionTabs.getState().tabs).toEqual([claude, codex])
    expect(useSessionTabs.getState().activeKey).toBe(codex.key)

    // Back on an unpinned tab, a notification for a session not yet open appends a new tab instead of overwriting it.
    useSessionTabs.setState({ activeKey: claude.key })
    expect(openSessionTabForUrl('/d/hub/s/ag~3', true, '/')).toBe(true)
    expect(useSessionTabs.getState().tabs).toEqual([claude, codex, makeSessionTab('hub', 'ag~3')])
    expect(useSessionTabs.getState().activeKey).toBe('hub/ag~3')

    // Non-session URLs, phone layouts (split=false), and disabled tabs leave tabs untouched.
    expect(openSessionTabForUrl('/inbox?item=7', true, '/')).toBe(false)
    expect(openSessionTabForUrl('/d/hub/s/other-4', false, '/')).toBe(false)
    useSessionTabs.getState().setEnabled(false)
    expect(openSessionTabForUrl('/d/hub/s/other-5', true, '/')).toBe(false)
    expect(useSessionTabs.getState().tabs).toEqual([claude, codex, makeSessionTab('hub', 'ag~3')])
  })
})
