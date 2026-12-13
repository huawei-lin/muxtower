import { RouterProvider, createMemoryHistory, createRootRoute, createRoute, createRouter } from '@tanstack/react-router'
import { render, screen } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { beforeAll, expect, it, vi } from 'vitest'
import { wholeSession } from '@/fixtures/session'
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

function interrupted(id: string, conversation: boolean, kept = true) {
  const session = wholeSession({ id, name: 'Plan the launch', cwd: '/work', state: 'unknown', interrupted_at: '2026-12-01T09:00:00Z' })
  const read: string[] = []
  server.use(
    http.get(`${DAEMON_URL}/v1/sessions`, () =>
      HttpResponse.json([{ ...session, capabilities: { ...session.capabilities, screen: false, keys: [], conversation } }]),
    ),
    http.get(`${DAEMON_URL}/v1/nodes`, () => HttpResponse.json([])),
    http.get(`${DAEMON_URL}/v1/project-colours`, () => HttpResponse.json({})),
    http.post(`${DAEMON_URL}/v1/sessions/${id}/read`, () => new HttpResponse(null, { status: 204 })),
    http.get(`${DAEMON_URL}/v1/me`, () => HttpResponse.json({ features: {} })),
    http.get(`${DAEMON_URL}/v1/sessions/${id}/conversation`, () => {
      read.push(id)
      if (!kept)
        return HttpResponse.json({ detail: 'its conversation cannot be found here (its transcript or history is gone)' }, { status: 503 })
      return HttpResponse.json({ session_id: id, latest_seq: 1, items: [{ seq: 1, kind: 'reply', text: 'Here is the plan.' }] })
    }),
  )
  return read
}

it('an interrupted session whose conversation is kept shows it, read-only, under Start again', async () => {
  interrupted('kept', true)
  openSession(addDaemon().id, 'kept')
  expect(await screen.findByText('Here is the plan.', {}, { timeout: 10_000 })).toBeVisible()
  expect(screen.getByText('Interrupted by a restart')).toBeVisible()
  expect(screen.getByRole('button', { name: /Start again/ })).toBeVisible()
  expect(screen.queryByRole('textbox', { name: 'Message the agent' })).toBeNull() // nothing runs to write to
})

it('an interrupted session with no conversation to read shows only Start again, and asks for none', async () => {
  const read = interrupted('none', false)
  openSession(addDaemon().id, 'none')
  expect(await screen.findByText('Interrupted by a restart', {}, { timeout: 10_000 })).toBeVisible()
  expect(screen.queryByText('Here is the plan.')).toBeNull()
  expect(read).toEqual([])
})

it('an interrupted session whose kept conversation is gone (503) says so calmly in its panel: no red banner', async () => {
  const read = interrupted('gone', true, false)
  openSession(addDaemon().id, 'gone')
  expect(await screen.findByText('Its conversation is not on this machine any more.', {}, { timeout: 10_000 })).toBeVisible()
  expect(read).toEqual(['gone'])
  expect(screen.getByRole('button', { name: /Start again/ })).toBeVisible()
  expect(screen.queryByText(/cannot be found here/)).toBeNull() // the daemon's words are not shown as an error
  expect(screen.queryByRole('alert')).toBeNull()
})
