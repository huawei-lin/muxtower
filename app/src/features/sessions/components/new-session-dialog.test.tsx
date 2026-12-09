import { RouterProvider, createMemoryHistory, createRootRoute, createRouter } from '@tanstack/react-router'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { expect, it } from 'vitest'
import type { AccountInfo, NodeInfo } from '@/lib/api/types'
import { addDaemon, wrapper } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import { NewSessionDialog, type NewSessionPreset } from './new-session-dialog'

/** The dialog open on a daemon whose default folder is ~/projects; what Start sends is collected. */
function show(preset?: (daemonId: string) => NewSessionPreset, accounts?: AccountInfo[], nodes: Partial<NodeInfo>[] = []) {
  const sent: Record<string, unknown>[] = []
  server.use(
    http.get(`${DAEMON_URL}/v1/me`, () =>
      HttpResponse.json({ token_name: 'phone', daemon_name: 'box', default_folder: '~/projects', accounts }),
    ),
    http.get(`${DAEMON_URL}/v1/runtimes`, () =>
      HttpResponse.json([{ name: 'claude-code', binary: 'claude', available: true, headless: false }]),
    ),
    http.get(`${DAEMON_URL}/v1/nodes`, () => HttpResponse.json(nodes)),
    http.get(`${DAEMON_URL}/v1/sessions`, () => HttpResponse.json([])),
    http.post(`${DAEMON_URL}/v1/sessions`, async ({ request }) => {
      sent.push((await request.json()) as Record<string, unknown>)
      return HttpResponse.json({ id: 'new1', name: 'new1' })
    }),
  )
  const daemon = addDaemon()
  const root = createRootRoute({ component: () => <NewSessionDialog open preset={preset?.(daemon.id)} trigger={<span />} /> })
  const router = createRouter({ routeTree: root, history: createMemoryHistory() })
  const Wrapper = wrapper()
  render(
    <Wrapper>
      <RouterProvider router={router} />
    </Wrapper>,
  )
  return sent
}

it('starts with an empty folder, the default shown in its place, and starts there when left empty', async () => {
  const sent = show()
  const folder = await screen.findByRole('combobox')
  await waitFor(() => expect(folder).toHaveAttribute('placeholder', 'Default: ~/projects'))
  expect(folder).toHaveValue('')
  fireEvent.click(await screen.findByRole('button', { name: 'Start' }))
  await waitFor(() => expect(sent).toHaveLength(1))
  expect(sent[0]).toMatchObject({ cwd: null, runtime: 'claude-code', prompt: null })
  expect(sent[0]).not.toHaveProperty('account_id')
})

it('a preset fills the folder; the first message is focused, and Enter starts it there with it', async () => {
  const sent = show((daemonId) => ({ daemonId, node: null, cwd: '/home/me/code/shop' }))
  const folder = await screen.findByRole('combobox')
  expect(folder).toHaveValue('/home/me/code/shop')
  const first = screen.getByRole('textbox', { name: /First message/ })
  expect(first).toHaveFocus()
  expect(screen.queryByText(/Role in/)).toBeNull() // no project: nothing to join
  fireEvent.change(first, { target: { value: 'Fix the flaky test' } })
  fireEvent.keyDown(first, { key: 'Enter', shiftKey: true }) // a new line, not a start
  expect(sent).toHaveLength(0)
  fireEvent.keyDown(first, { key: 'Enter' })
  await waitFor(() => expect(sent).toHaveLength(1))
  expect(sent[0]).toMatchObject({ cwd: '/home/me/code/shop', prompt: 'Fix the flaky test' })
})

it("started from a session, the new one is set to that session's project", async () => {
  const teams: Record<string, unknown>[] = []
  server.use(
    http.put(`${DAEMON_URL}/v1/sessions/new1/team`, async ({ request }) => {
      teams.push((await request.json()) as Record<string, unknown>)
      return HttpResponse.json({})
    }),
  )
  const sent = show((daemonId) => ({ daemonId, node: null, cwd: '/home/me/code/shop', project: 'acme/shop' }))
  expect(await screen.findByText(/Role in acme\/shop/)).toBeInTheDocument()
  fireEvent.click(await screen.findByRole('button', { name: 'Start' }))
  await waitFor(() => expect(teams).toHaveLength(1))
  expect(sent).toHaveLength(1)
  expect(teams[0]).toEqual({ project: 'acme/shop', rename_project: false })
})

it('from a session working deeper than it started: both folders, where it works now first and picked', async () => {
  const places = [
    { label: 'Where it works now' as const, cwd: '/home/me/workspace/launch-plan' },
    { label: 'Where it started' as const, cwd: '/home/me/workspace' },
  ]
  const sent = show((daemonId) => ({ daemonId, node: null, cwd: places[0]!.cwd, places }))
  const now = await screen.findByRole('button', { name: 'Where it works now: …/launch-plan' })
  const started = screen.getByRole('button', { name: 'Where it started: …/workspace' })
  expect(now.compareDocumentPosition(started) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  expect(now).toHaveAttribute('aria-pressed', 'true')
  expect(started).toHaveAttribute('aria-pressed', 'false')
  expect(screen.getByRole('combobox')).toHaveValue('/home/me/workspace/launch-plan')
  fireEvent.click(started)
  expect(screen.getByRole('combobox')).toHaveValue('/home/me/workspace')
  expect(started).toHaveAttribute('aria-pressed', 'true')
  fireEvent.click(screen.getByRole('button', { name: 'Start' }))
  await waitFor(() => expect(sent).toHaveLength(1))
  expect(sent[0]).toMatchObject({ cwd: '/home/me/workspace' })
})

it('one folder: no choice to make, as before', async () => {
  show((daemonId) => ({ daemonId, node: null, cwd: '/home/me/workspace' }))
  expect(await screen.findByRole('combobox')).toHaveValue('/home/me/workspace')
  expect(screen.queryByRole('button', { name: /Where it/ })).toBeNull()
})

it('submits the configured account ID independently of the working folder', async () => {
  const sent = show(undefined, [{ id: 'work', runtime: 'claude-code', label: 'Work account' }])
  const account = await screen.findByRole('button', { name: 'Work account' })
  const folder = screen.getByRole('combobox')
  fireEvent.change(folder, { target: { value: '/srv/project' } })
  fireEvent.click(account)
  expect(account).toHaveAttribute('aria-pressed', 'true')
  fireEvent.click(screen.getByRole('button', { name: 'Start' }))
  await waitFor(() => expect(sent).toHaveLength(1))
  expect(sent[0]).toMatchObject({ cwd: '/srv/project', account_id: 'work' })
})

it('does not send an account selection to an older node', async () => {
  const sent = show(
    undefined,
    [{ id: 'work', runtime: 'claude-code', label: 'Work account' }],
    [
      {
        name: 'build-box',
        online: true,
        default_folder: '/srv',
        runtimes: [{ name: 'claude-code', binary: 'claude', available: true, has_hooks: true, headless: false, default_mode: 'agent' }],
      },
    ],
  )
  fireEvent.click(await screen.findByRole('button', { name: 'Work account' }))
  fireEvent.click(await screen.findByRole('button', { name: 'build-box' }))
  expect(screen.queryByRole('group', { name: 'Account' })).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'Start' }))
  await waitFor(() => expect(sent).toHaveLength(1))
  expect(sent[0]).toMatchObject({ node: 'build-box' })
  expect(sent[0]).not.toHaveProperty('account_id')
})

it('opens the configured account login on the node that refused the launch', async () => {
  const account: AccountInfo = { id: 'work', runtime: 'claude-code', label: 'Work' }
  show(
    (daemonId) => ({ daemonId, node: 'build-box', cwd: '/projects/shop' }),
    [],
    [
      {
        name: 'build-box',
        online: true,
        accounts: [account],
        runtimes: [{ name: 'claude-code', binary: 'claude', available: true, headless: false, has_hooks: true, default_mode: 'default' }],
      },
    ],
  )
  server.use(
    http.post(`${DAEMON_URL}/v1/sessions`, () =>
      HttpResponse.json(
        {
          detail: 'The login has expired.',
          code: 'agent_login_expired',
          login: { account_id: 'work', runtime: 'claude-code', machine: 'worker', login_command: 'claude auth login' },
        },
        { status: 409 },
      ),
    ),
    http.post(`${DAEMON_URL}/v1/accounts/claude-code/work/login`, ({ request }) => {
      expect(new URL(request.url).searchParams.get('node')).toBe('build-box')
      return HttpResponse.json({ id: 'attempt' })
    }),
    http.get(`${DAEMON_URL}/v1/accounts/claude-code/work/login/attempt`, () => HttpResponse.json({ screen: 'Waiting for sign-in' })),
  )
  const start = await screen.findByRole('button', { name: 'Start' })
  await waitFor(() => expect(start).toBeEnabled())
  fireEvent.click(start)
  fireEvent.click(await screen.findByRole('button', { name: 'Log in' }))
  expect(await screen.findByText('Waiting for sign-in')).toBeInTheDocument()
})

it('fetches live directory suggestions for the chosen computer and picks one by touch', async () => {
  const queries: Array<{ node: string | null; prefix: string | null }> = []
  const sent = show(
    undefined,
    [],
    [
      {
        name: 'mac-node',
        online: true,
        home_folder: '/Users/me',
        default_folder: '/Users/me',
        runtimes: [{ name: 'antigravity', binary: 'agy', available: true, headless: false, has_hooks: true, default_mode: 'agent' }],
      },
    ],
  )
  server.use(
    http.get(`${DAEMON_URL}/v1/folders`, ({ request }) => {
      const url = new URL(request.url)
      const node = url.searchParams.get('node')
      const prefix = url.searchParams.get('prefix')
      queries.push({ node, prefix })
      if (node === 'mac-node') {
        return HttpResponse.json({ folders: ['/Users/me/AgentProject', '/Users/me/AgentProject/muxtower'] })
      }
      return HttpResponse.json({ folders: ['/home/ubuntu/Unified_Latent_Reasoning'] })
    }),
  )
  fireEvent.click(await screen.findByRole('button', { name: 'mac-node' }))
  const folder = screen.getByRole('combobox', { name: 'Directory' })
  fireEvent.focus(folder)
  const option = await screen.findByRole('option', { name: '~/AgentProject' })
  expect(queries.some((q) => q.node === 'mac-node')).toBe(true)
  fireEvent.pointerDown(option, { pointerType: 'touch', clientX: 10, clientY: 10 })
  fireEvent.blur(folder)
  fireEvent.pointerUp(option, { pointerType: 'touch', clientX: 10, clientY: 10 })
  expect(folder).toHaveValue('~/AgentProject')
  fireEvent.click(screen.getByRole('button', { name: 'Start' }))
  await waitFor(() => expect(sent).toHaveLength(1))
  expect(sent[0]).toMatchObject({ cwd: '~/AgentProject', node: 'mac-node' })
})
