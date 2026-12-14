import { RouterProvider, createMemoryHistory, createRootRoute, createRoute, createRouter } from '@tanstack/react-router'
import { render, screen } from '@testing-library/react'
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
