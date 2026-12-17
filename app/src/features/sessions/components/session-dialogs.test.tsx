import { RouterProvider, createMemoryHistory, createRootRoute, createRouter } from '@tanstack/react-router'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { expect, it } from 'vitest'
import type { Session } from '@/lib/api/types'
import { addDaemon, wrapper } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import { SessionActions } from './session-actions'
import { ArchiveDialog } from './session-dialogs'

const base = {
  id: 's1', name: 'Release notes', runtime: 'claude-code', source: 'remote_control', origin: 'claude_desktop',
  state: 'idle', needs_attention: false, notify: 'all', updated_at: '2026-11-04T10:00:00Z',
} // prettier-ignore
const caps = { screen: false, conversation: true, keys: [], resize: false, terminate: false, rename: true, archive: true }

function renderActions(session: Session) {
  const daemon = addDaemon()
  const root = createRootRoute({
    component: () => (
      <SessionActions daemonId={daemon.id} session={session}>
        {(actions) => (
          <div>
            {actions.map((a) => (
              <button key={a.id} onClick={a.run}>
                {a.label}
              </button>
            ))}
          </div>
        )}
      </SessionActions>
    ),
  })
  const router = createRouter({ routeTree: root, history: createMemoryHistory() })
  const Wrapper = wrapper()
  render(
    <Wrapper>
      <RouterProvider router={router} />
    </Wrapper>,
  )
}

function watchRequests() {
  const asked: { path: string; body: unknown }[] = []
  server.use(
    http.post(`${DAEMON_URL}/v1/sessions/s1/:action`, async ({ request, params }) => {
      asked.push({ path: String(params.action), body: await request.json().catch(() => null) })
      return new HttpResponse(null, { status: 204 })
    }),
  )
  return asked
}

it('a session in the desktop app is hidden, not archived, and the dialog says why', async () => {
  const asked = watchRequests()
  renderActions({ ...base, capabilities: { ...caps, archive_ends: false } } as unknown as Session)
  fireEvent.click(await screen.findByRole('button', { name: 'Archive' }))
  expect(await screen.findByText(/runs in Claude's desktop app, which muxtower cannot end/)).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Hide' }))
  await waitFor(() => expect(asked).toEqual([{ path: 'hide', body: { hidden: true } }])) // never /archive
})

it('a session muxtower can end is archived as before', async () => {
  const asked = watchRequests()
  renderActions({ ...base, tmux_pane: '%1', capabilities: { ...caps, archive_ends: true } } as unknown as Session)
  fireEvent.click(await screen.findByRole('button', { name: 'Archive' }))
  expect(await screen.findByText(/This ends the agent/)).toBeInTheDocument()
  fireEvent.click(screen.getAllByRole('button', { name: 'Archive' }).at(-1)!)
  await waitFor(() => expect(asked.map((a) => a.path)).toEqual(['archive']))
})

// A made-up session; its state decides how much archiving it weighs.
const pane = {
  id: 's1', name: 'Plan the launch', runtime: 'claude-code', source: 'launched', machine: 'build-box', cwd: '/srv/app',
  tmux_pane: '%1', state: 'idle', needs_attention: false, notify: 'all', unread: false, updated_at: '2026-11-04T10:00:00Z',
  capabilities: { screen: true, conversation: true, keys: [], resize: true, terminate: true, rename: true, archive: true },
} // prettier-ignore

function archive(session: Partial<Session>) {
  const daemon = addDaemon()
  const Wrapper = wrapper()
  const dialog = (s: Partial<Session>) => (
    <Wrapper>
      <ArchiveDialog daemonId={daemon.id} session={{ ...pane, ...s } as unknown as Session} onClose={() => {}} />
    </Wrapper>
  )
  const { rerender } = render(dialog(session))
  return { rerender: (s: Partial<Session>) => rerender(dialog(s)) }
}

const action = () => screen.getByRole('button', { name: /^Archive/ })
const cancel = () => screen.getByRole('button', { name: 'Cancel' })
const dialog = () => screen.getByRole('alertdialog', { name: 'Archive Plan the launch?' })

it('an idle session: normal, on its action, Enter archives', () => {
  archive({})
  expect(action()).toHaveFocus()
  expect(action()).toHaveAttribute('aria-keyshortcuts', 'Enter')
  expect(dialog()).not.toHaveTextContent('mid-task')
})

it('a working session: destructive, on Cancel, and it says the agent is stopped mid-task', () => {
  archive({ state: 'busy' })
  expect(cancel()).toHaveFocus()
  expect(action()).toHaveAttribute('aria-keyshortcuts', 'Control+Enter')
  expect(action().className).toContain('bg-danger')
  expect(dialog()).toHaveTextContent('Plan the launch is working. Archiving stops its agent mid-task.')
})

it('a session waiting on a question or an approval: destructive too', () => {
  archive({ state: 'needs_permission', needs_attention: true })
  expect(cancel()).toHaveFocus()
  expect(dialog()).toHaveTextContent('Plan the launch is waiting on you. Archiving stops its agent mid-task.')
})

it('an interrupted one runs nothing: normal', () => {
  archive({ state: 'busy', interrupted_at: '2026-11-04T10:00:00Z' })
  expect(action()).toHaveFocus()
})

it('follows the session while open: it starts working, Enter no longer archives; the focus stays', () => {
  const { rerender } = archive({})
  expect(action()).toHaveFocus()
  rerender({ state: 'busy' })
  expect(action()).toHaveAttribute('aria-keyshortcuts', 'Control+Enter')
  expect(action()).toHaveFocus() // not moved under the owner's hands
})

it('a thread archived in its agent’s own service says so with the agent’s label, or its runtime from an older daemon', () => {
  const thread = { tmux_pane: null, source: 'codex', runtime: 'codex', capabilities: { ...caps, archive_ends_agent_history: true } }
  const { rerender } = archive({ ...thread, runtime_label: 'Codex' } as unknown as Partial<Session>)
  expect(screen.getByText(/This archives the thread in Codex, which ends it\./)).toBeInTheDocument()
  rerender(thread as unknown as Partial<Session>) // no runtime_label: a daemon from before it
  expect(screen.getByText(/This archives the thread in codex, which ends it\./)).toBeInTheDocument()
})

it('a pane linked to its agent’s own server is not on Remote Control; a daemon before `remote_control` is read as before', () => {
  const linked = { remote_id: 'ses_demo', capabilities: { ...pane.capabilities, remote_control: false } }
  const { rerender } = archive(linked as unknown as Partial<Session>)
  expect(screen.getByText(/This ends the agent and closes its tmux pane\./)).toBeInTheDocument()
  expect(screen.queryByText(/Remote Control/)).toBeNull()
  rerender({ remote_id: 'cse_demo', capabilities: { ...pane.capabilities, remote_control: true } } as unknown as Partial<Session>)
  expect(screen.getByText(/archives it on Remote Control/)).toBeInTheDocument()
  rerender({ remote_id: 'cse_demo', capabilities: pane.capabilities } as unknown as Partial<Session>) // the field missing
  expect(screen.getByText(/archives it on Remote Control/)).toBeInTheDocument()
})

it('Team opens the session’s Team dialog, titled by its project', async () => {
  renderActions({ ...base, project: 'acme/billing', capabilities: caps } as unknown as Session)
  fireEvent.click(await screen.findByRole('button', { name: 'Team' }))
  expect(await screen.findByRole('dialog', { name: 'Team · acme/billing' })).toHaveAccessibleDescription('Release notes')
})
