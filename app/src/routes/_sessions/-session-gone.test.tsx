import { RouterProvider, createMemoryHistory, createRootRoute, createRoute, createRouter } from '@tanstack/react-router'
import { fireEvent, render, screen } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { beforeAll, expect, it, vi } from 'vitest'
import { wholeSession } from '@/fixtures/session'
import { useSessionViews } from '@/features/sessions/store'
import { useOutbox } from '@/lib/outbox'
import { addDaemon, wrapper } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import { Route } from './d.$daemonId.s.$sessionId'

vi.mock('@/features/terminal/components/terminal-view', () => ({ TerminalView: () => null }))

// The router plugin splits a route's component into a chunk of its own (`autoCodeSplitting`), loaded on its first
// render: here, the page's ~240 modules transformed then, 2 s on a quiet machine and many more under load, all
// inside a findBy's 1 s wait (which found an empty body). Loaded once before, as loading, so the tests time the
// page alone.
beforeAll(() => (Route.options.component as { preload?: () => Promise<void> }).preload?.(), 60_000)

// The real page, under the ids the app's route tree gives it.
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

it('a session its hub no longer lists: says so and where to look, and nothing else', async () => {
  server.use(http.get(`${DAEMON_URL}/v1/sessions`, () => HttpResponse.json([])))
  const { container } = openSession(addDaemon().id, 'gone')
  expect(await screen.findByText('This session is not here any more', {}, { timeout: 10_000 })).toBeVisible()
  expect(screen.getByText('It ended, or was archived.')).toBeVisible()
  expect(container.textContent).not.toContain('//')
})

it.each([
  ['a choice dialog: a send that fails is still a failed message with Retry', false],
  ['a text dialog (takes_text): what is typed into it is never tracked as a message', true],
])('%s', async (_, takesText) => {
  const daemonId = addDaemon().id
  const id = 'dialog'
  const outboxKey = `${daemonId}/${id}`
  useOutbox.setState({ sent: {} })
  useSessionViews.getState().setView(outboxKey, 'conversation')
  const session = wholeSession({
    id,
    name: 'Dialog',
    cwd: '/work',
    state: 'needs_answer',
    pending: { state: 'needs_answer', kind: 'dialog', takes_text: takesText },
    matched_rule: 'example-dialog',
  })
  const requests: unknown[] = []
  server.use(
    http.get(`${DAEMON_URL}/v1/sessions`, () => HttpResponse.json([session])),
    http.get(`${DAEMON_URL}/v1/nodes`, () => HttpResponse.json([])),
    http.get(`${DAEMON_URL}/v1/project-colours`, () => HttpResponse.json({})),
    http.post(`${DAEMON_URL}/v1/sessions/${id}/read`, () => new HttpResponse(null, { status: 204 })),
    http.post(`${DAEMON_URL}/v1/sessions/${id}/resize/release`, () => new HttpResponse(null, { status: 204 })),
    http.get(`${DAEMON_URL}/v1/me`, () => HttpResponse.json({ features: {} })),
    http.get(`${DAEMON_URL}/v1/sessions/${id}/screen`, () => HttpResponse.json({ text: '' })),
    http.get(`${DAEMON_URL}/v1/sessions/${id}/conversation`, () =>
      HttpResponse.json({ session_id: id, latest_seq: 1, items: [{ seq: 1, kind: 'reply', text: 'Previous reply' }] }),
    ),
    http.post(`${DAEMON_URL}/v1/sessions/${id}/input`, async ({ request }) => {
      requests.push(await request.json())
      return HttpResponse.json({ detail: 'Input failed' }, { status: 409 })
    }),
  )
  openSession(daemonId, id)
  await screen.findByText('Previous reply')
  fireEvent.change(screen.getByRole('textbox', { name: 'Message the agent' }), { target: { value: 'Try this' } })
  fireEvent.click(screen.getByRole('button', { name: 'Send' }))
  expect(await screen.findByText(/Input failed/)).toBeVisible()
  expect(requests).toEqual([expect.objectContaining({ text: 'Try this' })])
  if (takesText) {
    expect(requests[0]).toMatchObject({ dialog_rule: 'example-dialog' })
    expect(useOutbox.getState().sent[outboxKey]).toBeUndefined()
    expect(screen.queryByRole('button', { name: 'Retry' })).toBeNull()
  } else {
    expect(screen.getByText('Try this')).toBeVisible()
    expect(screen.getByRole('button', { name: 'Retry' })).toBeVisible()
  }
})
