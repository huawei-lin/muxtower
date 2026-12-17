import { RouterProvider, createMemoryHistory, createRootRoute, createRoute, createRouter } from '@tanstack/react-router'
import { fireEvent, render, screen } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { beforeAll, expect, it, vi } from 'vitest'
import { wholeSession } from '@/fixtures/session'
import { useSessionViews } from '@/features/sessions/store'
import { addDaemon, preloadRoute, wrapper } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import { Route } from './d.$daemonId.s.$sessionId'

vi.mock('@/features/terminal/components/terminal-view', () => ({ TerminalView: () => null }))

beforeAll(() => preloadRoute(Route), 60_000)

function openSession(daemonId: string, sessionId: string) {
  const root = createRootRoute()
  const layout = createRoute({ getParentRoute: () => root, id: '_sessions' })
  const page = createRoute({ getParentRoute: () => layout, path: 'd/$daemonId/s/$sessionId', component: Route.options.component })
  const router = createRouter({
    routeTree: root.addChildren([layout.addChildren([page])]),
    history: createMemoryHistory({ initialEntries: [`/d/${daemonId}/s/${sessionId}`] }),
  })
  const Wrapper = wrapper()
  return render(
    <Wrapper>
      <RouterProvider router={router as never} />
    </Wrapper>,
  )
}

function serve(session: ReturnType<typeof wholeSession>) {
  const read: string[] = []
  server.use(
    http.get(`${DAEMON_URL}/v1/sessions`, () => HttpResponse.json([session])),
    http.get(`${DAEMON_URL}/v1/nodes`, () => HttpResponse.json([])),
    http.get(`${DAEMON_URL}/v1/project-colours`, () => HttpResponse.json({})),
    http.post(`${DAEMON_URL}/v1/sessions/${session.id}/read`, () => new HttpResponse(null, { status: 204 })),
    http.get(`${DAEMON_URL}/v1/me`, () => HttpResponse.json({ features: {} })),
    http.get(`${DAEMON_URL}/v1/sessions/${session.id}/conversation`, () => {
      read.push(session.id)
      return HttpResponse.json({ session_id: session.id, latest_seq: 0, items: [] })
    }),
  )
  return read
}

it('an archived session that never had a conversation says so, calmly, and asks for none', async () => {
  const base = wholeSession({ id: 'never', name: 'Plan the launch', cwd: '/work', archived_at: '2026-12-01T09:00:00Z' })
  const read = serve({ ...base, capabilities: { ...base.capabilities, screen: false, keys: [], conversation: false } })
  openSession(addDaemon().id, 'never')
  expect(await screen.findByText('No conversation yet', {}, { timeout: 10_000 })).toBeVisible()
  expect(screen.getByText('Nothing was said in this session.')).toBeVisible()
  expect(read).toEqual([])
})

it('a pane whose agent has no conversation yet shows the same empty state in its conversation view', async () => {
  const base = wholeSession({ id: 'fresh', name: 'Plan the launch', cwd: '/work', state: 'idle' })
  const read = serve({ ...base, capabilities: { ...base.capabilities, screen: true, conversation: true } })
  const daemon = addDaemon()
  useSessionViews.getState().setView(`${daemon.id}/fresh`, 'conversation')
  openSession(daemon.id, 'fresh')
  expect(await screen.findByText('No conversation yet', {}, { timeout: 10_000 })).toBeVisible()
  expect(read).toEqual(['fresh'])
  expect(screen.getByRole('textbox', { name: 'Message the agent' })).toBeVisible() // the first message goes from here
})

it('a conversation that cannot be read says so by its banner alone, not also "No conversation yet"', async () => {
  const base = wholeSession({ id: 'broken', name: 'Plan the launch', cwd: '/work', state: 'idle' })
  serve({ ...base, capabilities: { ...base.capabilities, screen: true, conversation: true } })
  server.use(
    http.get(`${DAEMON_URL}/v1/sessions/broken/conversation`, () =>
      HttpResponse.json({ detail: 'its conversation cannot be read now' }, { status: 503 }),
    ),
  )
  const daemon = addDaemon()
  useSessionViews.getState().setView(`${daemon.id}/broken`, 'conversation')
  openSession(daemon.id, 'broken')
  expect(await screen.findByText(/cannot be read now/, {}, { timeout: 10_000 })).toBeVisible()
  expect(screen.queryByText('No conversation yet')).toBeNull()
})

it('an interrupted session with no conversation shows its Start again, not "No conversation yet"', async () => {
  const base = wholeSession({ id: 'stopped', name: 'Plan the launch', cwd: '/work', interrupted_at: '2026-12-01T09:00:00Z' })
  serve({ ...base, capabilities: { ...base.capabilities, screen: false, keys: [], conversation: false } })
  openSession(addDaemon().id, 'stopped')
  expect(await screen.findByText('Interrupted by a restart', {}, { timeout: 10_000 })).toBeVisible()
  expect(screen.queryByText('No conversation yet')).toBeNull()
})

it('the empty conversation of a session with a terminal offers Show terminal, remembered for that session', async () => {
  const base = wholeSession({ id: 'stuck', name: 'Plan the launch', cwd: '/work', state: 'idle' })
  serve({ ...base, capabilities: { ...base.capabilities, screen: true, conversation: true } })
  const daemon = addDaemon()
  openSession(daemon.id, 'stuck') // never switched: it opens on its conversation
  const show = await screen.findByRole('button', { name: 'Show terminal' }, { timeout: 10_000 })
  expect(screen.getByRole('radio', { name: 'Conversation' })).toHaveAttribute('aria-checked', 'true')
  fireEvent.click(show)
  expect(screen.getByRole('radio', { name: 'Terminal' })).toHaveAttribute('aria-checked', 'true')
  expect(useSessionViews.getState().views[`${daemon.id}/stuck`]).toBe('terminal')
})

it('an archived session with an empty conversation has no Show terminal: it has no terminal', async () => {
  const base = wholeSession({ id: 'gone', name: 'Plan the launch', cwd: '/work', archived_at: '2026-12-01T09:00:00Z' })
  serve({ ...base, capabilities: { ...base.capabilities, screen: false, keys: [], conversation: true } })
  openSession(addDaemon().id, 'gone')
  expect(await screen.findByText('No conversation yet', {}, { timeout: 10_000 })).toBeVisible()
  expect(screen.queryByRole('button', { name: 'Show terminal' })).toBeNull()
})
