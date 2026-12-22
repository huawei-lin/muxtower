import { RouterProvider, createMemoryHistory, createRootRoute, createRoute, createRouter } from '@tanstack/react-router'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { beforeAll, expect, it, vi } from 'vitest'
import { wholeSession } from '@/fixtures/session'
import { useSessionViews } from '@/features/sessions/store'
import type { PendingAction } from '@/lib/api/types'
import { useOutbox } from '@/lib/outbox'
import { addDaemon, preloadRoute, wrapper } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import { Route } from './d.$daemonId.s.$sessionId'

vi.mock('@/features/terminal/components/terminal-view', () => ({ TerminalView: () => null }))

// The page's own chunk (~240 modules, seconds under load), loaded before the tests time it (`preloadRoute`).
beforeAll(() => preloadRoute(Route), 60_000)

/** How long the page, drawn whole, or an answer of its hub's may take to show. Each wait ends as soon as it is there;
 *  the 1 s Testing Library gives by default is not enough on a loaded machine. Below the test's own 15 s, so what never
 *  comes is named. */
const SHOWN = { timeout: 10_000 }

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
  expect(await screen.findByText('This session is not here any more', {}, SHOWN)).toBeVisible()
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
  await screen.findByText('Previous reply', {}, SHOWN)
  fireEvent.change(screen.getByRole('textbox', { name: 'Message the agent' }), { target: { value: 'Try this' } })
  fireEvent.click(screen.getByRole('button', { name: 'Send' }))
  expect(await screen.findByText(/Input failed/, {}, SHOWN)).toBeVisible()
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

it('the agent’s own panel open (/config): one line with Close (Esc), no prompt card; closed, the line goes', async () => {
  const daemonId = addDaemon().id
  const id = 'panel'
  const panel: PendingAction = {
    state: 'idle',
    kind: 'panel',
    detail: null,
    tool_name: null,
    recommended: null,
    questions: [],
    options: [],
  }
  let closed = false
  const session = () =>
    wholeSession({ id, name: 'Panel', cwd: '/work', state: 'idle', needs_attention: false, pending: closed ? null : panel })
  server.use(
    http.get(`${DAEMON_URL}/v1/sessions`, () => HttpResponse.json([session()])),
    http.get(`${DAEMON_URL}/v1/nodes`, () => HttpResponse.json([])),
    http.get(`${DAEMON_URL}/v1/project-colours`, () => HttpResponse.json({})),
    http.post(`${DAEMON_URL}/v1/sessions/${id}/read`, () => new HttpResponse(null, { status: 204 })),
    http.post(`${DAEMON_URL}/v1/sessions/${id}/resize/release`, () => new HttpResponse(null, { status: 204 })),
    http.get(`${DAEMON_URL}/v1/me`, () => HttpResponse.json({ features: {} })),
    http.get(`${DAEMON_URL}/v1/sessions/${id}/screen`, () => HttpResponse.json({ text: '' })),
    http.get(`${DAEMON_URL}/v1/sessions/${id}/conversation`, () => HttpResponse.json({ session_id: id, latest_seq: 0, items: [] })),
    http.post(`${DAEMON_URL}/v1/sessions/${id}/deny`, () => {
      closed = true
      return HttpResponse.json({ session_id: id, state: 'idle', option: null })
    }),
  )
  openSession(daemonId, id)
  const strip = await screen.findByRole('button', { name: /^Settings open in the terminal.*Close \(Esc\)/ }, SHOWN)
  expect(screen.queryByRole('button', { name: /Deny/ })).toBeNull() // nothing asked: no prompt card
  fireEvent.click(strip)
  await waitFor(() => expect(screen.queryByRole('button', { name: /Settings open in the terminal/ })).toBeNull(), SHOWN)
})

it('Alt+V switches to the other view, even while typing, and back', async () => {
  const daemonId = addDaemon().id
  const id = 'views'
  useSessionViews.getState().setView(`${daemonId}/${id}`, 'terminal')
  const session = wholeSession({ id, name: 'Views', cwd: '/work', state: 'idle' })
  server.use(
    http.get(`${DAEMON_URL}/v1/sessions`, () => HttpResponse.json([session])),
    http.get(`${DAEMON_URL}/v1/nodes`, () => HttpResponse.json([])),
    http.get(`${DAEMON_URL}/v1/project-colours`, () => HttpResponse.json({})),
    http.post(`${DAEMON_URL}/v1/sessions/${id}/read`, () => new HttpResponse(null, { status: 204 })),
    http.post(`${DAEMON_URL}/v1/sessions/${id}/resize/release`, () => new HttpResponse(null, { status: 204 })),
    http.get(`${DAEMON_URL}/v1/me`, () => HttpResponse.json({ features: {} })),
    http.get(`${DAEMON_URL}/v1/sessions/${id}/screen`, () => HttpResponse.json({ text: '' })),
    http.get(`${DAEMON_URL}/v1/sessions/${id}/conversation`, () => HttpResponse.json({ session_id: id, latest_seq: 0, items: [] })),
  )
  openSession(daemonId, id)
  const terminal = await screen.findByRole('radio', { name: 'Terminal' }, SHOWN)
  const conversation = screen.getByRole('radio', { name: 'Conversation' })
  expect(terminal).toHaveAttribute('aria-checked', 'true')
  const box = screen.getByRole('textbox', { name: 'Message the agent' })
  box.focus()
  fireEvent.keyDown(box, { code: 'KeyV', key: '√', altKey: true }) // Option+V on a Mac types "√": by the key
  expect(conversation).toHaveAttribute('aria-checked', 'true')
  fireEvent.keyDown(box, { code: 'KeyV', key: 'v', altKey: true })
  expect(terminal).toHaveAttribute('aria-checked', 'true')
})
