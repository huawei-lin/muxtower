import { renderHook } from '@testing-library/react'
import { beforeEach, describe, expect, it } from 'vitest'
import type { Session } from '@/lib/api/types'
import type { Daemon } from '@/lib/daemons/types'
import type { SessionEntry } from '../model/facets'
import { makeSessionTab } from '../model/tabs'
import { useSessionTabs } from '../tabs-store'
import { useSessionTabsSync } from './use-session-tabs-sync'

const daemon = { id: 'd1', name: 'hub', url: 'http://hub.test', token: 't' } as Daemon

const makeEntry = (id: string, name: string): SessionEntry => ({
  key: `d1/${id}`,
  daemon,
  session: { id, name, runtime: 'claude-code' } as Session,
})

describe('useSessionTabsSync', () => {
  beforeEach(() => {
    localStorage.clear()
    useSessionTabs.setState({ enabled: true, tabs: [], activeKey: null })
  })

  it('opens on first session, replaces active on normal switch, and keeps explicit new tabs', () => {
    const entries = [makeEntry('s1', 'One'), makeEntry('s2', 'Two'), makeEntry('s3', 'Three')]
    const { rerender } = renderHook(
      ({ open, list, active }: { open: { daemonId: string; sessionId: string } | undefined; list: SessionEntry[]; active: boolean }) =>
        useSessionTabsSync(open, list, active),
      {
        initialProps: {
          open: { daemonId: 'd1', sessionId: 's1' } as { daemonId: string; sessionId: string } | undefined,
          list: entries,
          active: true,
        },
      },
    )
    expect(useSessionTabs.getState().tabs).toEqual([makeSessionTab('d1', 's1', 'One')])

    // Normal click to s2 replaces s1 in place
    rerender({ open: { daemonId: 'd1', sessionId: 's2' }, list: entries, active: true })
    expect(useSessionTabs.getState().tabs).toEqual([makeSessionTab('d1', 's2', 'Two')])

    // Explicit open in new tab before navigating keeps both
    useSessionTabs.getState().openTab(makeSessionTab('d1', 's3', 'Three'), { mode: 'new' })
    rerender({ open: { daemonId: 'd1', sessionId: 's3' }, list: entries, active: true })
    expect(useSessionTabs.getState().tabs).toEqual([makeSessionTab('d1', 's2', 'Two'), makeSessionTab('d1', 's3', 'Three')])

    // Clicking existing tab s2 keeps order unchanged
    rerender({ open: { daemonId: 'd1', sessionId: 's2' }, list: entries, active: true })
    expect(useSessionTabs.getState().tabs).toEqual([makeSessionTab('d1', 's2', 'Two'), makeSessionTab('d1', 's3', 'Three')])

    // Switching folders/scopes (open becomes undefined) then clicking s1 replaces the last active tab (s2), never adding a new tab
    rerender({ open: undefined, list: entries, active: true })
    rerender({ open: { daemonId: 'd1', sessionId: 's1' }, list: entries, active: true })
    expect(useSessionTabs.getState().tabs.map((t) => t.key)).toEqual(['d1/s1', 'd1/s3'])
  })

  it('syncs live renames and leaves tabs untouched while inactive', () => {
    const { rerender } = renderHook(
      ({ open, list, active }: { open?: { daemonId: string; sessionId: string }; list: SessionEntry[]; active: boolean }) =>
        useSessionTabsSync(open, list, active),
      { initialProps: { open: { daemonId: 'd1', sessionId: 's1' }, list: [makeEntry('s1', 'Before')], active: false } },
    )
    expect(useSessionTabs.getState().tabs).toEqual([])

    rerender({ open: { daemonId: 'd1', sessionId: 's1' }, list: [makeEntry('s1', 'Before')], active: true })
    expect(useSessionTabs.getState().tabs).toEqual([makeSessionTab('d1', 's1', 'Before')])

    rerender({ open: { daemonId: 'd1', sessionId: 's1' }, list: [makeEntry('s1', 'After')], active: true })
    expect(useSessionTabs.getState().tabs).toEqual([makeSessionTab('d1', 's1', 'After')])
  })
})
