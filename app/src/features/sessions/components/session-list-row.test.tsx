import { RouterProvider, createMemoryHistory, createRootRoute, createRouter } from '@tanstack/react-router'
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import { HOLD_MS } from '@/components/ui/press'
import { describe, expect, it, vi } from 'vitest'
import type { Session } from '@/lib/api/types'
import type { Daemon } from '@/lib/daemons/types'
import { wrapper } from '@/test/render'
import { SessionListRow } from './session-list-row'
import { makeSessionTab } from '../model/tabs'
import { useSessionTabs } from '../tabs-store'

const daemon = { id: 'd1', name: 'hub', url: 'http://hub.test', token: 't' } as Daemon
const session = {
  id: 's1',
  name: 'Round two',
  runtime: 'claude-code',
  cwd: '/home/me/projects/web',
  source: 'adopted',
  machine: 'hub',
  state: 'idle',
  needs_attention: false,
  notify: 'all',
  capabilities: { rename: true, archive: true, terminate: true, place: true },
  updated_at: '2026-10-25T10:00:00Z',
} as unknown as Session

async function renderRow(on: Daemon = daemon) {
  const root = createRootRoute({ component: () => <SessionListRow entry={{ key: `${on.id}/s1`, daemon: on, session }} /> })
  const router = createRouter({ routeTree: root, history: createMemoryHistory() })
  const Wrapper = wrapper()
  render(
    <Wrapper>
      <RouterProvider router={router} />
    </Wrapper>,
  )
  return screen.findByRole('link')
}

describe('SessionListRow', () => {
  it('opens its menu on a right click or a long press, instead of the browser’s', async () => {
    const row = await renderRow()
    expect(screen.queryByRole('menu')).toBeNull()
    expect(fireEvent.contextMenu(row, { clientX: 40, clientY: 12 })).toBe(false) // not the browser's own menu
    expect(await screen.findByRole('menu')).toBeInTheDocument()
    expect(screen.getByRole('menuitem', { name: /Pin/ })).toBeInTheDocument()
    expect(screen.getByRole('menuitemradio', { name: /All/ })).toBeInTheDocument()
  })

  it('a long press on its role or folder (nothing cut) still opens its menu', async () => {
    for (const key of ['role', 'folder']) {
      const row = await renderRow()
      const field = row.querySelector<HTMLElement>(`[data-row-line="place"] [data-field="${key}"]`)!
      fireEvent.pointerDown(field, { pointerType: 'touch', clientX: 40, clientY: 30 })
      await act(() => new Promise((done) => setTimeout(done, HOLD_MS + 20))) // held still past HOLD_MS
      expect(field).not.toHaveAttribute('data-revealed')
      expect(fireEvent.contextMenu(field, { clientX: 40, clientY: 30 })).toBe(false) // the row's, not the browser's
      fireEvent.pointerUp(field, { pointerType: 'touch' })
      expect(await screen.findByRole('menu')).toBeInTheDocument()
      cleanup()
    }
  })

  it('makes its ⋯ menu only once a mouse points at it or it takes focus (a long list draws no menus)', async () => {
    const row = await renderRow()
    expect(screen.queryByRole('button', { name: 'Actions for Round two' })).toBeNull()
    fireEvent.pointerEnter(row.parentElement!.parentElement!, { pointerType: 'touch' })
    expect(screen.queryByRole('button', { name: 'Actions for Round two' })).toBeNull() // a finger has its swipe tray
    fireEvent.focus(row)
    expect(screen.getByRole('button', { name: 'Actions for Round two', hidden: true })).toBeInTheDocument()
  })

  it('turns on marking read automatically from its menu, and then shows it on the row', async () => {
    const { http, HttpResponse } = await import('msw')
    const { addDaemon } = await import('@/test/render')
    const { DAEMON_URL, server } = await import('@/test/server')
    const hub = addDaemon()
    const bodies: unknown[] = []
    server.use(
      http.put(`${DAEMON_URL}/v1/sessions/s1/auto-read`, async ({ request }) => {
        bodies.push(await request.json())
        return HttpResponse.json({ ...session, auto_read: true })
      }),
    )
    const row = await renderRow(hub)
    expect(screen.queryByRole('img', { name: 'Mark read automatically' })).toBeNull()
    fireEvent.contextMenu(row, { clientX: 40, clientY: 12 })
    const item = await screen.findByRole('menuitemcheckbox', { name: /Mark read automatically/ })
    expect(item).toHaveAttribute('aria-checked', 'false')
    fireEvent.click(item)
    await vi.waitFor(() => expect(bodies).toEqual([{ auto_read: true }]))
  })
})

describe('the open session’s row', () => {
  it('marked unread from its menu, it leaves the session first, then marks it (being shown would read it again)', async () => {
    const { Outlet, createRoute } = await import('@tanstack/react-router')
    const { http, HttpResponse } = await import('msw')
    const { addDaemon } = await import('@/test/render')
    const { DAEMON_URL, server } = await import('@/test/server')
    const hub = addDaemon()
    const order: string[] = []
    server.use(
      http.post(`${DAEMON_URL}/v1/sessions/s1/read`, async ({ request }) => {
        order.push(`read ${JSON.stringify(await request.json())} at ${router.state.location.pathname}`)
        return new HttpResponse(null, { status: 204 })
      }),
    )
    const root = createRootRoute()
    const sessions = createRoute({
      getParentRoute: () => root,
      id: '_sessions',
      component: () => (
        <>
          <SessionListRow entry={{ key: `${hub.id}/s1`, daemon: hub, session }} />
          <Outlet />
        </>
      ),
    })
    const list = createRoute({ getParentRoute: () => sessions, path: '/' })
    const page = createRoute({ getParentRoute: () => sessions, path: 'd/$daemonId/s/$sessionId' })
    const router = createRouter({
      routeTree: root.addChildren([sessions.addChildren([list, page])]),
      history: createMemoryHistory({ initialEntries: [`/d/${hub.id}/s/s1`] }),
    })
    const Wrapper = wrapper()
    render(
      <Wrapper>
        <RouterProvider router={router} />
      </Wrapper>,
    )
    fireEvent.contextMenu(await screen.findByRole('link'), { clientX: 40, clientY: 12 })
    fireEvent.click(await screen.findByRole('menuitem', { name: /unread/i }))
    await vi.waitFor(() => expect(order).toEqual(['read {"read":false} at /']))
  })
})

describe('the row’s menu from the keyboard', () => {
  it('opens on "." (or Shift+F10) on the focused row, shows each item’s key, and a key does the item', async () => {
    const { http, HttpResponse } = await import('msw')
    const { DAEMON_URL, server } = await import('@/test/server')
    const pinned: unknown[] = []
    server.use(
      http.post(`${DAEMON_URL}/v1/sessions/s1/pin`, async ({ request }) => {
        pinned.push(await request.json())
        return new HttpResponse(null, { status: 204 })
      }),
    )
    const { addDaemon } = await import('@/test/render')
    const row = await renderRow(addDaemon())
    row.focus()
    fireEvent.keyDown(row, { key: '.' })
    const menu = await screen.findByRole('menu')
    const rename = screen.getByRole('menuitem', { name: /Rename/ })
    expect(rename).toHaveAttribute('aria-keyshortcuts', 'R')
    expect(screen.getByRole('menuitem', { name: /unread/i })).toHaveAttribute('aria-keyshortcuts', 'U')
    // One key each: no two items share one.
    const keys = [...menu.querySelectorAll('[data-shortcut]')].map((el) => el.getAttribute('data-shortcut'))
    expect(new Set(keys).size).toBe(keys.length)
    fireEvent.keyDown(menu, { key: 'p' })
    await vi.waitFor(() => expect(pinned).toHaveLength(1))
    await vi.waitFor(() => expect(screen.queryByRole('menu')).toBeNull()) // done, and closed
  })
})

describe('a session a restart interrupted', () => {
  it('offers Start again and Archive (its history kept), never Delete', async () => {
    const { createRootRoute: root, createRouter: router } = await import('@tanstack/react-router')
    const interrupted = { ...session, interrupted_at: '2026-11-15T08:00:00Z', capabilities: { archive: true } } as unknown as Session
    const tree = root({ component: () => <SessionListRow entry={{ key: 'd1/s1', daemon, session: interrupted }} /> })
    const Wrapper = wrapper()
    render(
      <Wrapper>
        <RouterProvider router={router({ routeTree: tree, history: createMemoryHistory() })} />
      </Wrapper>,
    )
    fireEvent.contextMenu(await screen.findByRole('link'), { clientX: 40, clientY: 12 })
    await screen.findByRole('menu')
    expect(screen.getByRole('menuitem', { name: /Start again/ })).toBeInTheDocument()
    expect(screen.getByRole('menuitem', { name: /Archive/ })).toBeInTheDocument()
    expect(screen.queryByRole('menuitem', { name: /Delete/ })).toBeNull()
  })
})

describe('multi-tab opening actions on a session row', () => {
  it('offers Open in new tab in its menu and opens on Cmd/Ctrl+click and middle-click when tabs are active', async () => {
    const { Outlet, createRoute } = await import('@tanstack/react-router')
    useSessionTabs.setState({ enabled: true, tabs: [makeSessionTab('d1', 'existing', 'Existing')] })
    const root = createRootRoute()
    const sessions = createRoute({
      getParentRoute: () => root,
      id: '_sessions',
      component: () => (
        <>
          <SessionListRow entry={{ key: 'd1/s1', daemon, session }} context={{ tabs: true }} />
          <Outlet />
        </>
      ),
    })
    const list = createRoute({ getParentRoute: () => sessions, path: '/' })
    const page = createRoute({ getParentRoute: () => sessions, path: 'd/$daemonId/s/$sessionId' })
    const router = createRouter({
      routeTree: root.addChildren([sessions.addChildren([list, page])]),
      history: createMemoryHistory({ initialEntries: ['/d/d1/s/existing'] }),
    })
    const Wrapper = wrapper()
    render(
      <Wrapper>
        <RouterProvider router={router} />
      </Wrapper>,
    )

    const link = await screen.findByRole('link')
    fireEvent.click(link, { ctrlKey: true, button: 0 })
    expect(useSessionTabs.getState().tabs.map((t) => t.key)).toEqual(['d1/existing', 'd1/s1'])
    await vi.waitFor(() => expect(router.state.location.pathname).toBe('/d/d1/s/s1'))

    // Reset and verify middle-click
    useSessionTabs.setState({ enabled: true, tabs: [makeSessionTab('d1', 'existing', 'Existing')] })
    fireEvent(link, new MouseEvent('auxclick', { bubbles: true, cancelable: true, button: 1 }))
    expect(useSessionTabs.getState().tabs.map((t) => t.key)).toEqual(['d1/existing', 'd1/s1'])

    // Reset and verify menu item
    useSessionTabs.setState({ enabled: true, tabs: [makeSessionTab('d1', 'existing', 'Existing')] })
    fireEvent.contextMenu(link, { clientX: 40, clientY: 12 })
    fireEvent.click(await screen.findByRole('menuitem', { name: /Open in new tab/ }))
    expect(useSessionTabs.getState().tabs.map((t) => t.key)).toEqual(['d1/existing', 'd1/s1'])
  })

  it('omits Open in new tab from the row menu when tabs are off', async () => {
    const row = await renderRow()
    fireEvent.contextMenu(row, { clientX: 40, clientY: 12 })
    await screen.findByRole('menu')
    expect(screen.queryByRole('menuitem', { name: /Open in new tab/ })).toBeNull()
  })
})

describe('the context ring', () => {
  const near = (tokens: number, stale = false) =>
    ({
      ...session,
      context: {
        tokens,
        threshold: 400_000,
        threshold_source: 'model_default',
        window: 1_000_000,
        model: 'm',
        read_at: '2026-10-25T10:00:00Z',
        stale,
      },
    }) as Session

  async function routed(shown: Session) {
    const { createRoute } = await import('@tanstack/react-router')
    const { http, HttpResponse } = await import('msw')
    const { addDaemon } = await import('@/test/render')
    const { DAEMON_URL, server } = await import('@/test/server')
    const hub = addDaemon()
    server.use(http.get(`${DAEMON_URL}/v1/sessions/s1/usage`, () => HttpResponse.json({ detail: 'none' }, { status: 404 })))
    const root = createRootRoute({ component: () => <SessionListRow entry={{ key: `${hub.id}/s1`, daemon: hub, session: shown }} /> })
    const page = createRoute({ getParentRoute: () => root, path: 'd/$daemonId/s/$sessionId' })
    const router = createRouter({ routeTree: root.addChildren([page]), history: createMemoryHistory() })
    const Wrapper = wrapper()
    render(
      <Wrapper>
        <RouterProvider router={router} />
      </Wrapper>,
    )
    await screen.findByRole('link')
    return router
  }

  it('shows only near the threshold: below it the avatar is no target of its own', async () => {
    await routed(near(200_000))
    expect(screen.queryByRole('img', { name: /^Context/ })).toBeNull()
    expect(document.querySelector('[data-tile-bar]')).toBeNull()
  })

  it('hides on a stale reading', async () => {
    await routed(near(380_000, true))
    expect(screen.queryByRole('img', { name: /^Context/ })).toBeNull()
  })

  it('a bar along the avatar: a tap on the avatar opens the usage, not the session; a tap elsewhere opens the session', async () => {
    const router = await routed(near(344_000))
    const avatar = screen.getByRole('img', { name: 'Context 86% of 400k (approximate)' })
    expect(avatar.querySelector('[data-tile-bar]')).not.toBeNull()
    fireEvent.click(avatar)
    expect(await screen.findByRole('dialog', { name: 'Context & usage' })).toBeInTheDocument()
    expect(await screen.findByText('No usage data for this session’s agent.')).toBeInTheDocument()
    expect(router.state.location.pathname).toBe('/')
    fireEvent.keyDown(document.activeElement!, { key: 'Escape' })
    await vi.waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    fireEvent.click(screen.getByText('Round two'))
    await vi.waitFor(() => expect(router.state.location.pathname).toMatch(/^\/d\/.+\/s\/s1$/))
  })
})
