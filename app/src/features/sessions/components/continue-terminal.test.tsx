import { Outlet, RouterProvider, createMemoryHistory, createRootRoute, createRoute, createRouter, useParams } from '@tanstack/react-router'
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { expect, it } from 'vitest'
import type { Continuation, Session } from '@/lib/api/types'
import { addDaemon, wrapper } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import { ContinueLink } from './continue-dialog'
import { SessionActions } from './session-actions'

const desk = {
  id: 'cse_desk', name: 'Plan the launch', runtime: 'claude-code', source: 'remote_control', origin: 'claude_desktop',
  machine: 'build-box', cwd: '/srv/shop', state: 'idle', needs_attention: false, notify: 'all', unread: false,
  updated_at: '2026-11-04T10:00:00Z',
  capabilities: { screen: false, conversation: true, keys: ['Escape'], resize: false, terminate: false, rename: false,
                  archive: true, archive_ends: false, continue_terminal: true },
  continue_blocked: null,
} as unknown as Session // prettier-ignore

const ready: Continuation = { step: 'ready', reason: null, machine: 'build-box', session_id: null, retry: false }

function renderWith(element: (daemonId: string) => React.ReactNode) {
  const daemon = addDaemon()
  const root = createRootRoute({ component: () => <Outlet /> })
  const home = createRoute({ getParentRoute: () => root, path: '/', component: () => element(daemon.id) })
  const opened = createRoute({
    getParentRoute: () => root,
    path: '/d/$daemonId/s/$sessionId',
    component: function Opened() {
      return <p>opened {useParams({ strict: false }).sessionId}</p>
    },
  })
  const router = createRouter({ routeTree: root.addChildren([home, opened]), history: createMemoryHistory() })
  const Wrapper = wrapper()
  render(
    <Wrapper>
      <RouterProvider router={router} />
    </Wrapper>,
  )
}

function renderActions(session: Session) {
  renderWith((daemonId) => (
    <SessionActions daemonId={daemonId} session={session}>
      {(actions) => (
        <div>
          {actions.map((a) => (
            <button key={a.id} onClick={a.run} disabled={Boolean(a.disabled)} title={a.disabled}>
              {a.label}
            </button>
          ))}
        </div>
      )}
    </SessionActions>
  ))
}

/** The daemon's side: what GET says (in turn, the last one kept), and POST's answer, once `release` lets it. */
function daemon(checks: Continuation[], answer: () => Response) {
  const posted: number[] = []
  const bodies: unknown[] = []
  let release: () => void = () => {}
  const held = new Promise<void>((resolve) => (release = resolve))
  server.use(
    http.get(`${DAEMON_URL}/v1/sessions/cse_desk/continue`, () => HttpResponse.json(checks.length > 1 ? checks.shift() : checks[0])),
    http.post(`${DAEMON_URL}/v1/sessions/cse_desk/continue`, async ({ request }) => {
      posted.push(1)
      bodies.push(await request.json().catch(() => null))
      await held
      return answer()
    }),
  )
  return { posted, bodies, release }
}

it('a Claude-app session offers Continue in terminal; one that cannot now says why; others do not', async () => {
  renderActions(desk)
  expect(await screen.findByRole('button', { name: 'Continue in terminal' })).toBeEnabled()
})

it('the menu item says why it cannot be continued now', async () => {
  renderActions({ ...desk, continue_blocked: "Wait until it's idle: it is in the middle of a turn" } as Session)
  const item = await screen.findByRole('button', { name: 'Continue in terminal' })
  expect(item).toBeDisabled()
  expect(item).toHaveAttribute('title', "Wait until it's idle: it is in the middle of a turn")
})

it('a session the daemon does not offer it for has no such item', async () => {
  renderActions({ ...desk, capabilities: { ...desk.capabilities, continue_terminal: false } } as Session)
  await screen.findByRole('button', { name: 'Team' })
  expect(screen.queryByRole('button', { name: 'Continue in terminal' })).toBeNull()
})

it('it says what happens, shows its progress, then opens the pane session', async () => {
  const closing = { ...ready, step: 'closing' } as Continuation
  const starting = { ...ready, step: 'starting' } as Continuation
  const { posted, release } = daemon([ready, closing, starting], () =>
    HttpResponse.json({ ...ready, step: 'done', session_id: 'build-box-pane' }),
  )
  renderActions(desk)
  fireEvent.click(await screen.findByRole('button', { name: 'Continue in terminal' }))
  expect(
    await screen.findByText(/closes in the Claude app and goes on in a terminal on build-box.*still follow it from the Claude apps/),
  ).toBeInTheDocument()
  const run = await screen.findAllByRole('button', { name: 'Continue in terminal' })
  await waitFor(() => expect(run.at(-1)).toBeEnabled())
  fireEvent.click(run.at(-1)!)
  expect(await screen.findByText('Closing it in the Claude app…')).toBeInTheDocument()
  expect(await screen.findByText('Starting it here…', {}, { timeout: 3000 })).toBeInTheDocument()
  await act(async () => release())
  expect(await screen.findByText('opened build-box-pane')).toBeInTheDocument()
  expect(posted).toEqual([1])
})

it('when its transcript is not there, the dialog says so and does not run it', async () => {
  const { posted } = daemon([{ ...ready, step: 'blocked', reason: 'Its transcript is not on build-box' }], () => HttpResponse.json(ready))
  renderActions(desk)
  fireEvent.click(await screen.findByRole('button', { name: 'Continue in terminal' }))
  expect(await screen.findByText('Its transcript is not on build-box')).toBeInTheDocument()
  expect(screen.getAllByRole('button', { name: 'Continue in terminal' }).at(-1)).toBeDisabled()
  expect(posted).toEqual([])
})

it('a pane that did not start is said so, with Retry', async () => {
  const why = 'It is closed in the Claude app, but did not start on build-box: claude exited as it started'
  const failed = { ...ready, step: 'failed', reason: why, retry: true } as Continuation
  const { posted, release } = daemon([ready], () => HttpResponse.json(failed))
  release()
  renderActions(desk)
  fireEvent.click(await screen.findByRole('button', { name: 'Continue in terminal' }))
  const run = await screen.findAllByRole('button', { name: 'Continue in terminal' })
  await waitFor(() => expect(run.at(-1)).toBeEnabled())
  fireEvent.click(run.at(-1)!)
  expect(await screen.findByText(why)).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Retry' }))
  await waitFor(() => expect(posted).toEqual([1, 1]))
})

it('a refusal before anything was done is said in the dialog', async () => {
  const { release } = daemon([ready], () => HttpResponse.json({ detail: 'build-box is offline' }, { status: 409 }))
  release()
  renderActions(desk)
  fireEvent.click(await screen.findByRole('button', { name: 'Continue in terminal' }))
  const run = await screen.findAllByRole('button', { name: 'Continue in terminal' })
  await waitFor(() => expect(run.at(-1)).toBeEnabled())
  fireEvent.click(run.at(-1)!)
  expect(await screen.findByText('build-box is offline')).toBeInTheDocument()
})

it('the message box note of a Claude-app session links to it', async () => {
  daemon([ready], () => HttpResponse.json(ready))
  renderWith((daemonId) => <ContinueLink daemonId={daemonId} session={desk} />)
  fireEvent.click(await screen.findByRole('button', { name: 'Continue in terminal' }))
  expect(await screen.findByRole('dialog')).toBeInTheDocument()
})

it('shows the target Default login before continuing and with the result', async () => {
  const login_notice = 'build-box will use its default login (not identified).'
  const { release } = daemon([{ ...ready, login_notice }], () =>
    HttpResponse.json({ ...ready, step: 'done', session_id: 'new-session', login_notice }),
  )
  renderWith((daemonId) => <ContinueLink daemonId={daemonId} session={desk} />)
  fireEvent.click(await screen.findByRole('button', { name: 'Continue in terminal' }))
  expect(await screen.findByText(login_notice)).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Continue in terminal' }))
  release()
  const open = await screen.findByRole('button', { name: 'Open session' })
  expect(screen.getByText(login_notice)).toBeInTheDocument()
  fireEvent.click(open)
  expect(await screen.findByText('opened new-session')).toBeInTheDocument()
})

it('an archived session whose continue did not start offers it again, as Retry, without a second archive', async () => {
  const why = 'It is closed in the Claude app, but did not start on build-box: the Claude app on build-box still has it open'
  const failed = { ...ready, step: 'failed', reason: why, retry: true } as Continuation
  const { posted, bodies, release } = daemon([failed], () => HttpResponse.json({ ...ready, step: 'done', session_id: 'build-box-pane' }))
  release()
  const archived = { ...desk, archived_at: '2026-11-04T10:05:00Z', capabilities: { ...desk.capabilities, resume: false } } as Session
  renderActions(archived)
  fireEvent.click(await screen.findByRole('button', { name: 'Continue in terminal' }))
  expect(await screen.findByText(why)).toBeInTheDocument()
  fireEvent.click(await screen.findByRole('button', { name: 'Retry' }))
  expect(await screen.findByText('opened build-box-pane')).toBeInTheDocument()
  expect(posted).toEqual([1])
  expect(bodies).toEqual([{ wait_for_app: false }])
})

it('while the Claude app has it open, it says so first and archives only to wait for the app', async () => {
  const app_open = 'The Claude app on build-box has this conversation open: close it there first.'
  const { bodies, release } = daemon([{ ...ready, app_open }], () =>
    HttpResponse.json({ ...ready, step: 'done', session_id: 'build-box-pane' }),
  )
  release()
  renderActions(desk)
  fireEvent.click(await screen.findByRole('button', { name: 'Continue in terminal' }))
  expect(await screen.findByText(app_open)).toBeInTheDocument()
  fireEvent.click(await screen.findByRole('button', { name: 'Archive and wait' }))
  expect(await screen.findByText('opened build-box-pane')).toBeInTheDocument()
  expect(bodies).toEqual([{ wait_for_app: true }])
})

/** The daemon's side for a run it goes on with: GET says `ready` until the POST, then each of `after` in turn
 *  (the last one kept). */
function background(after: Continuation[], answer: () => Response) {
  const posted: number[] = []
  server.use(
    http.get(`${DAEMON_URL}/v1/sessions/cse_desk/continue`, () =>
      HttpResponse.json(posted.length === 0 ? ready : after.length > 1 ? after.shift() : after[0]),
    ),
    http.post(`${DAEMON_URL}/v1/sessions/cse_desk/continue`, () => {
      posted.push(1)
      return answer()
    }),
  )
  return { posted }
}

it('the daemon answers at once and goes on: followed until its pane runs, which opens', async () => {
  const closing = { ...ready, step: 'closing' } as Continuation
  const starting = { ...ready, step: 'starting' } as Continuation
  const done = { ...ready, step: 'done', session_id: 'build-box-pane' } as Continuation
  background([closing, starting, done], () => HttpResponse.json(closing))
  renderActions(desk)
  fireEvent.click(await screen.findByRole('button', { name: 'Continue in terminal' }))
  const run = await screen.findAllByRole('button', { name: 'Continue in terminal' })
  await waitFor(() => expect(run.at(-1)).toBeEnabled())
  fireEvent.click(run.at(-1)!)
  expect(await screen.findByText('opened build-box-pane', {}, { timeout: 5000 })).toBeInTheDocument()
})

it.each([
  ['a gateway that gave up on it (504)', () => HttpResponse.json({ detail: 'Gateway Timeout' }, { status: 504 })],
  ['a lost answer', () => HttpResponse.error()],
])('%s is followed as maybe running, not said as a failure', async (_, answer) => {
  const starting = { ...ready, step: 'starting' } as Continuation
  const done = { ...ready, step: 'done', session_id: 'build-box-pane' } as Continuation
  const { posted } = background([starting, done], answer)
  renderActions(desk)
  fireEvent.click(await screen.findByRole('button', { name: 'Continue in terminal' }))
  const run = await screen.findAllByRole('button', { name: 'Continue in terminal' })
  await waitFor(() => expect(run.at(-1)).toBeEnabled())
  fireEvent.click(run.at(-1)!)
  expect(await screen.findByText('opened build-box-pane', {}, { timeout: 5000 })).toBeInTheDocument()
  expect(screen.queryByText(/Gateway Timeout|Failed to fetch/)).toBeNull()
  expect(posted).toEqual([1])
})

it('a lost answer for a run that never began says so', async () => {
  background([ready], () => HttpResponse.json({ detail: 'Bad Gateway' }, { status: 502 }))
  renderActions(desk)
  fireEvent.click(await screen.findByRole('button', { name: 'Continue in terminal' }))
  const run = await screen.findAllByRole('button', { name: 'Continue in terminal' })
  await waitFor(() => expect(run.at(-1)).toBeEnabled())
  fireEvent.click(run.at(-1)!)
  expect(await screen.findByText('Bad Gateway', {}, { timeout: 5000 })).toBeInTheDocument()
})

it('an unsure POST whose run is not saved yet at the first read is read again before an error is said', async () => {
  const starting = { ...ready, step: 'starting' } as Continuation
  const done = { ...ready, step: 'done', session_id: 'build-box-pane' } as Continuation
  // GET still says ready once after the POST (its run not saved yet), then it goes on.
  background([ready, starting, done], () => HttpResponse.json({ detail: 'Gateway Timeout' }, { status: 504 }))
  renderActions(desk)
  fireEvent.click(await screen.findByRole('button', { name: 'Continue in terminal' }))
  const run = await screen.findAllByRole('button', { name: 'Continue in terminal' })
  await waitFor(() => expect(run.at(-1)).toBeEnabled())
  fireEvent.click(run.at(-1)!)
  expect(await screen.findByText('opened build-box-pane', {}, { timeout: 8000 })).toBeInTheDocument()
  expect(screen.queryByText('Gateway Timeout')).toBeNull()
})
