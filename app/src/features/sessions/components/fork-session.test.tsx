import { RouterProvider, createMemoryHistory, createRootRoute, createRoute, createRouter } from '@tanstack/react-router'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { expect, it } from 'vitest'
import type { Session } from '@/lib/api/types'
import { wholeSession } from '@/fixtures/session'
import { addDaemon, wrapper } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import { SessionActionsMenu } from './session-actions-menu'

function mount(session: Session) {
  const daemon = addDaemon()
  server.use(http.get(`${DAEMON_URL}/v1/nodes`, () => HttpResponse.json([])))
  const root = createRootRoute()
  const index = createRoute({
    getParentRoute: () => root,
    path: '/',
    component: () => <SessionActionsMenu daemonId={daemon.id} session={session} />,
  })
  const detail = createRoute({
    getParentRoute: () => root,
    path: '/d/$daemonId/s/$sessionId',
    component: () => {
      const { sessionId } = detail.useParams()
      return <div data-testid="opened-session">{sessionId}</div>
    },
  })
  const router = createRouter({
    routeTree: root.addChildren([index, detail]),
    history: createMemoryHistory({ initialEntries: ['/'] }),
  })
  const Wrapper = wrapper()
  render(
    <Wrapper>
      <RouterProvider router={router} />
    </Wrapper>,
  )
  return { daemon, router }
}

function sessionWith(fork: boolean, overrides: { id: string; name: string; fork_of?: string }): Session {
  const base = wholeSession({
    id: overrides.id,
    name: overrides.name,
    runtime: 'claude-code',
    cwd: '/srv/app',
    source: 'launched',
    state: 'idle',
    needs_attention: false,
    notify: 'all',
    updated_at: '2026-11-04T10:00:00Z',
    fork_of: overrides.fork_of ?? null,
  })
  return { ...base, capabilities: { ...base.capabilities, fork } }
}

it('shows Fork session in the menu when capabilities.fork is true, forks, and navigates to the new session', async () => {
  const parent = sessionWith(true, { id: 's1', name: 'Main thread' })
  const created = sessionWith(true, { id: 's2', name: 'Main thread (fork)', fork_of: 's1' })
  let postedBody: unknown = null
  server.use(
    http.post(`${DAEMON_URL}/v1/sessions/s1/fork`, async ({ request }) => {
      postedBody = await request.json()
      return HttpResponse.json(created, { status: 201 })
    }),
  )

  mount(parent)
  fireEvent.pointerDown(await screen.findByRole('button', { name: 'More actions' }))
  const item = await screen.findByRole('menuitem', { name: /Fork session/ })
  expect(item).not.toHaveTextContent(/Branches this conversation/i)
  fireEvent.click(item)

  await waitFor(() => expect(screen.getByTestId('opened-session')).toHaveTextContent('s2'))
  expect(postedBody).toEqual({})
})

it('hides Fork session when capabilities.fork is false', async () => {
  mount(sessionWith(false, { id: 's1', name: 'No conv yet' }))
  fireEvent.pointerDown(await screen.findByRole('button', { name: 'More actions' }))
  await screen.findByRole('menuitem', { name: /Mark as unread/ })
  expect(screen.queryByRole('menuitem', { name: /Fork session/ })).toBeNull()
})

it('shows an error dialog when forking fails', async () => {
  server.use(
    http.post(`${DAEMON_URL}/v1/sessions/s1/fork`, () =>
      HttpResponse.json({ detail: 'the conversation transcript is missing' }, { status: 409 }),
    ),
  )

  mount(sessionWith(true, { id: 's1', name: 'Main thread' }))
  fireEvent.pointerDown(await screen.findByRole('button', { name: 'More actions' }))
  fireEvent.click(await screen.findByRole('menuitem', { name: /Fork session/ }))

  expect(await screen.findByRole('dialog', { name: 'Could not fork Main thread' })).toBeInTheDocument()
  expect(screen.getByText(/the conversation transcript is missing/)).toBeInTheDocument()
})
