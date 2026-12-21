import { RouterProvider, createMemoryHistory, createRootRoute, createRoute, createRouter } from '@tanstack/react-router'
import { fireEvent, render, screen } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { Session } from '@/lib/api/types'
import type { Daemon } from '@/lib/daemons/types'
import { wrapper } from '@/test/render'
import type { SessionEntry } from '../model/facets'
import { makeSessionTab } from '../model/tabs'
import { useSessionTabs } from '../tabs-store'
import { SessionTabBar } from './session-tab-bar'

const daemon = { id: 'd1', name: 'hub', url: 'http://hub.test', token: 't' } as Daemon

function entry(id: string, name: string, over: Partial<Session> = {}): SessionEntry {
  return {
    key: `d1/${id}`,
    daemon,
    session: {
      id,
      name,
      runtime: 'claude-code',
      source: 'launched',
      cwd: '/home/me/acme',
      machine: 'hub',
      state: 'idle',
      needs_attention: false,
      unread: false,
      notify: 'all',
      capabilities: {},
      updated_at: '2026-10-25T10:00:00Z',
      ...over,
    } as Session,
  }
}

async function renderBar(entries: SessionEntry[], initialPath = '/d/d1/s/s1', loading = false) {
  const root = createRootRoute()
  const list = createRoute({
    getParentRoute: () => root,
    path: '/',
    component: () => <SessionTabBar entries={entries} loading={loading} />,
  })
  const page = createRoute({
    getParentRoute: () => root,
    path: '/d/$daemonId/s/$sessionId',
    component: function Page() {
      const { daemonId, sessionId } = page.useParams()
      return <SessionTabBar entries={entries} activeKey={`${daemonId}/${sessionId}`} loading={loading} />
    },
  })
  const router = createRouter({
    routeTree: root.addChildren([list, page]),
    history: createMemoryHistory({ initialEntries: [initialPath] }),
  })
  const Wrapper = wrapper()
  render(
    <Wrapper>
      <RouterProvider router={router} />
    </Wrapper>,
  )
  await router.load()
  return { router }
}

describe('SessionTabBar', () => {
  beforeEach(() => {
    localStorage.clear()
    useSessionTabs.setState({ enabled: true, tabs: [] })
  })

  it('renders nothing when fewer than two tabs are open', async () => {
    await renderBar([])
    expect(screen.queryByRole('navigation', { name: 'Open sessions' })).toBeNull()

    useSessionTabs.setState({ enabled: true, tabs: [makeSessionTab('d1', 's1', 'Only one')] })
    await renderBar([entry('s1', 'Only one')])
    expect(screen.queryByRole('navigation', { name: 'Open sessions' })).toBeNull()
  })

  it('shows an active goal as working on a tab between turns', async () => {
    useSessionTabs.setState({ enabled: true, tabs: [makeSessionTab('d1', 's1', 'Goal'), makeSessionTab('d1', 's2', 'Other')] })
    await renderBar([entry('s1', 'Goal', { state: 'idle', goal: 'Evaluate v4' }), entry('s2', 'Other')])
    expect(await screen.findByRole('img', { name: 'Working' })).toBeInTheDocument()
    expect(screen.getByRole('img', { name: 'Idle' })).toBeInTheDocument()
  })

  it('shows live status icons across runtimes, unread emphasis, and cached names for missing sessions', async () => {
    useSessionTabs.setState({
      enabled: true,
      tabs: [makeSessionTab('d1', 's1', 'Claude'), makeSessionTab('d1', 's2', 'Codex'), makeSessionTab('d1', 's3', 'Removed')],
    })
    await renderBar([
      entry('s1', 'Claude live', { runtime: 'claude-code', state: 'busy' }),
      entry('s2', 'Codex live', { runtime: 'codex', state: 'idle', unread: true }),
    ])

    const activeLink = await screen.findByRole('link', { name: /Claude live/ })
    expect(activeLink).toHaveAttribute('aria-current', 'page')
    expect(screen.getByRole('img', { name: 'Working' })).toBeInTheDocument()

    const unreadLink = screen.getByRole('link', { name: /Codex live/ })
    expect(unreadLink.className).toContain('font-semibold')
    expect(screen.getByRole('img', { name: 'Finished, unread' })).toBeInTheDocument()

    expect(screen.getByRole('link', { name: 'Removed' })).toBeInTheDocument()
  })

  it('closes the active tab with × or middle-click, navigates to the adjacent tab, and hides once one tab remains', async () => {
    useSessionTabs.setState({
      enabled: true,
      tabs: [makeSessionTab('d1', 's1', 'One'), makeSessionTab('d1', 's2', 'Two'), makeSessionTab('d1', 's3', 'Three')],
    })
    const { router } = await renderBar([entry('s1', 'One'), entry('s2', 'Two'), entry('s3', 'Three')], '/d/d1/s/s1')

    fireEvent.click(await screen.findByRole('button', { name: 'Close One' }))
    expect(useSessionTabs.getState().tabs.map((t) => t.key)).toEqual(['d1/s2', 'd1/s3'])
    await vi.waitFor(() => expect(router.state.location.pathname).toBe('/d/d1/s/s2'))

    const twoTab = (await screen.findByRole('link', { name: /Two/ })).parentElement!
    fireEvent(twoTab, new MouseEvent('auxclick', { bubbles: true, cancelable: true, button: 1 }))
    expect(useSessionTabs.getState().tabs.map((t) => t.key)).toEqual(['d1/s3'])
    await vi.waitFor(() => expect(router.state.location.pathname).toBe('/d/d1/s/s3'))
    expect(screen.queryByRole('navigation', { name: 'Open sessions' })).toBeNull()
  })

  it('reorders tabs with Alt+ArrowRight and Alt+ArrowLeft from the keyboard', async () => {
    useSessionTabs.setState({
      enabled: true,
      tabs: [makeSessionTab('d1', 's1', 'One'), makeSessionTab('d1', 's2', 'Two')],
    })
    await renderBar([entry('s1', 'One'), entry('s2', 'Two')], '/d/d1/s/s1')

    const one = await screen.findByRole('link', { name: /One/ })
    fireEvent.keyDown(one, { key: 'ArrowRight', altKey: true })
    expect(useSessionTabs.getState().tabs.map((t) => t.key)).toEqual(['d1/s2', 'd1/s1'])

    fireEvent.keyDown(one, { key: 'ArrowLeft', altKey: true })
    expect(useSessionTabs.getState().tabs.map((t) => t.key)).toEqual(['d1/s1', 'd1/s2'])
  })

  it('shows a single pinned tab and toggles pin state from the tab button', async () => {
    useSessionTabs.setState({
      enabled: true,
      tabs: [{ ...makeSessionTab('d1', 's1', 'Pinned One'), pinned: true }],
      activeKey: 'd1/s1',
    })
    await renderBar([entry('s1', 'Pinned One')], '/d/d1/s/s1')

    const unpinBtn = await screen.findByRole('button', { name: 'Unpin tab Pinned One' })
    expect(unpinBtn).toHaveAttribute('aria-pressed', 'true')
    fireEvent.click(unpinBtn)
    expect(useSessionTabs.getState().tabs[0]?.pinned).toBeUndefined()
    // Only one unpinned tab left: the tab bar hides automatically.
    expect(screen.queryByRole('navigation', { name: 'Open sessions' })).toBeNull()
  })
})
