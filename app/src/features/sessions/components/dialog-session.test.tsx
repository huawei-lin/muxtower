import { RouterProvider, createMemoryHistory, createRootRoute, createRouter } from '@tanstack/react-router'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import type { ReactNode } from 'react'
import { describe, expect, it } from 'vitest'
import { PendingActionCard } from '@/features/approval/components/pending-action-card'
import { HeldInputControls } from '@/features/terminal/components/held-input-controls'
import type { PendingAction, Session } from '@/lib/api/types'
import type { Daemon } from '@/lib/daemons/types'
import { addDaemon, wrapper } from '@/test/render'
import { server } from '@/test/server'
import { SessionHeader } from './session-header'
import { SessionListRow } from './session-list-row'

// A Claude Code dialog muxtower knows only as one (made-up session): its title is the detail.
const pending: PendingAction = {
  state: 'needs_answer',
  kind: 'dialog',
  sender: null,
  detail: 'Resume this conversation?',
  tool_name: null,
  recommended: null,
  questions: [],
  options: [
    { key: '1', label: 'Resume' },
    { key: '2', label: 'Start a new conversation' },
  ],
}
const daemon = { id: 'd1', name: 'hub', url: 'http://hub.test', token: 't' } as Daemon
const session = {
  id: 's1',
  name: 'Plan the launch',
  runtime: 'claude-code',
  runtime_label: 'Claude Code',
  cwd: '/home/me/projects/web',
  source: 'launched',
  machine: 'hub',
  state: 'needs_answer',
  needs_attention: true,
  pending,
  notify: 'all',
  capabilities: {},
  updated_at: '2026-11-01T10:00:00Z',
} as unknown as Session

function renderRouted(node: ReactNode) {
  const root = createRootRoute({ component: () => node })
  const router = createRouter({ routeTree: root, history: createMemoryHistory() })
  const Wrapper = wrapper()
  render(
    <Wrapper>
      <RouterProvider router={router} />
    </Wrapper>,
  )
}

describe('a session waiting on a Claude Code dialog', () => {
  it('says so in its row, with the dialog’s title', async () => {
    renderRouted(<SessionListRow entry={{ key: 'd1/s1', daemon, session }} />)
    expect(await screen.findByText('Waiting on a Claude Code dialog: Resume this conversation?')).toBeInTheDocument()
  })

  it('from a daemon too old to send runtime_label, names the runtime instead', async () => {
    const { runtime_label: _, ...older } = session
    renderRouted(<SessionListRow entry={{ key: 'd1/s1', daemon, session: older as Session }} />)
    expect(await screen.findByText('Waiting on a claude-code dialog: Resume this conversation?')).toBeInTheDocument()
  })

  it('says so in its header badge', async () => {
    renderRouted(<SessionHeader daemonId="d1" session={session} />)
    expect(await screen.findByText('In a dialog')).toBeInTheDocument()
    expect(screen.queryByText('Has a question')).toBeNull()
  })

  it('shows the dialog’s title and its choices, and Esc as a key, not as Deny', () => {
    const { id } = addDaemon()
    const Wrapper = wrapper()
    render(
      <Wrapper>
        <PendingActionCard daemonId={id} sessionId="s1" pending={pending} agent="Claude Code" />
      </Wrapper>,
    )
    expect(screen.getByText('Waiting on a Claude Code dialog')).toBeInTheDocument()
    expect(screen.getByText('Resume this conversation?')).toBeInTheDocument()
    // Each choice numbered, as on screen (its digit picks it where the prompt is docked).
    expect(screen.getAllByRole('button').map((b) => b.textContent?.trim())).toEqual(['1Resume', '2Start a new conversation', 'Esc'])
    expect(screen.getByRole('button', { name: 'Esc' })).toHaveAccessibleDescription('Sends Esc to the agent')
  })

  it('without choices on screen, points at the screen', () => {
    const { id } = addDaemon()
    const Wrapper = wrapper()
    render(
      <Wrapper>
        <PendingActionCard daemonId={id} sessionId="s1" pending={{ ...pending, options: [], detail: null }} agent="Claude Code" />
      </Wrapper>,
    )
    expect(screen.getByText('Waiting on a Claude Code dialog')).toBeInTheDocument()
    expect(screen.getByText('Answer it on the screen, with the keys there.')).toBeInTheDocument()
  })
})

it.each([
  [true, 'Type the code in the message box and send'],
  [false, 'Type your answer in the message box and send'],
])('points a text dialog to the message box (login: %s)', (login, copy) => {
  const { id } = addDaemon()
  const Wrapper = wrapper()
  render(
    <Wrapper>
      <PendingActionCard daemonId={id} sessionId="s1" pending={{ ...pending, options: [], takes_text: true, login }} />
    </Wrapper>,
  )
  expect(screen.getByText(copy)).toBeInTheDocument()
})

it('shows held inputs, types one into the dialog, and cancels the other', async () => {
  const { id, url } = addDaemon()
  const resolved: string[] = []
  server.use(
    http.post(`${url}/v1/sessions/s1/held-inputs/:id/type-now`, ({ params }) => {
      resolved.push(`typed ${params.id}`)
      return new HttpResponse(null, { status: 204 })
    }),
    http.delete(`${url}/v1/sessions/s1/held-inputs/:id`, ({ params }) => {
      resolved.push(`cancelled ${params.id}`)
      return new HttpResponse(null, { status: 204 })
    }),
  )
  const Wrapper = wrapper()
  const view = (held_inputs: Session['held_inputs'], login_input_notice_id: string | null = null) => (
    <Wrapper>
      <HeldInputControls daemonId={id} session={{ ...session, held_inputs, login_input_notice_id }} />
    </Wrapper>
  )
  const { rerender } = render(
    view([
      { id: 'first', delivery: 'auto' },
      { id: 'second', delivery: 'owner' },
    ]),
  )
  expect(screen.getByText('Message 1 held for a dialog')).toBeInTheDocument()
  expect(screen.getByText('Message 2 held for a dialog · waiting for you')).toBeInTheDocument()
  fireEvent.click(screen.getAllByRole('button', { name: 'Type it into the dialog now' })[0]!)
  await waitFor(() => expect(resolved).toEqual(['typed first']))
  rerender(view([{ id: 'second', delivery: 'owner' }]))
  await waitFor(() => expect(screen.getByRole('button', { name: 'Cancel' })).toBeEnabled())
  fireEvent.click(screen.getByRole('button', { name: 'Cancel' }))
  await waitFor(() => expect(resolved).toEqual(['typed first', 'cancelled second']))
  rerender(view([], 'discard'))
  expect(screen.getByText('A message held during a login was not sent')).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Type it into the dialog now' })).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'Dismiss login notice' }))
  expect(screen.queryByText('A message held during a login was not sent')).toBeNull()
  rerender(view([], 'another-discard'))
  expect(screen.getByText('A message held during a login was not sent')).toBeInTheDocument()
  rerender(
    <Wrapper>
      <HeldInputControls daemonId={id} session={{ ...session, held_inputs: [], held_not_sent: 2 }} />
    </Wrapper>,
  )
  expect(screen.getByText('2 held messages were not sent: the session was archived first')).toBeInTheDocument()
})
