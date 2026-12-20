import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { expect, it } from 'vitest'
import type { PendingAction } from '@/lib/api/types'
import { addDaemon, wrapper } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import { PendingActionCard } from './pending-action-card'
import { QuickApproval } from './quick-approval'

const held: PendingAction = {
  state: 'needs_permission',
  kind: 'peer_message',
  sender: 'builder-7',
  detail: 'Please rerun the lint step\nand tell me what fails.',
  tool_name: null,
  recommended: null,
  questions: [],
  options: [
    { key: '1', label: 'Deny — drop it and tell the sender it was declined' },
    { key: '2', label: 'Deliver this message to Claude' },
  ],
}

it('a message held from another session: who sent it, what it says, Deliver and Deny, no default', async () => {
  const picked: unknown[] = []
  server.use(
    http.post(`${DAEMON_URL}/v1/sessions/s1/approve`, async ({ request }) => {
      picked.push(await request.json())
      return HttpResponse.json({ session_id: 's1', state: 'needs_permission', option: '2' })
    }),
    http.get(`${DAEMON_URL}/v1/sessions`, () => HttpResponse.json([])),
  )
  const { id } = addDaemon()
  const Wrapper = wrapper()
  render(
    <Wrapper>
      <PendingActionCard daemonId={id} sessionId="s1" pending={held} />
    </Wrapper>,
  )
  expect(screen.getByText('Message from builder-7')).toBeInTheDocument()
  expect(screen.getByText(/Please rerun the lint step/)).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: /Deny \(Esc\)/ })).toBeNull() // its own Deny, not Esc
  expect(screen.getAllByRole('button').map((b) => b.textContent?.trim())).toEqual(['Deliver', 'Deny'])
  fireEvent.click(screen.getByRole('button', { name: 'Deliver' }))
  await waitFor(() => expect(picked).toEqual([{ option: '2', expected: null }]))
})

it('a trust prompt with no recommended choice: no option stands out, and the list row offers no quick approve', () => {
  const trust: PendingAction = {
    state: 'needs_trust',
    detail: '/srv/acme/plan-the-launch',
    tool_name: null,
    recommended: null, // the daemon never recommends trusting
    questions: [],
    options: [
      { key: '1', label: 'No, exit' },
      { key: '2', label: 'Yes, I trust this folder' },
    ],
  }
  const { id } = addDaemon()
  const Wrapper = wrapper()
  render(
    <Wrapper>
      <PendingActionCard daemonId={id} sessionId="s1" pending={trust} />
      <div data-testid="row">
        <QuickApproval daemonId={id} sessionId="s1" pending={trust} />
      </div>
    </Wrapper>,
  )
  for (const label of ['No, exit', 'Yes, I trust this folder']) {
    const option = screen.getByRole('button', { name: label })
    expect(option.className).not.toContain('bg-success') // the recommended choice's colour
    expect(option.querySelector('svg')).toBeNull() // nor its tick
  }
  expect(screen.getByTestId('row')).toBeEmptyDOMElement()
})

it('a trust prompt muxtower left to the owner says why, with the choices as on screen', () => {
  const trust: PendingAction = {
    state: 'needs_trust',
    detail: '/home/dev/trees/acme-web-fix',
    tool_name: null,
    recommended: null,
    questions: [],
    note: 'Not trusted for you: .claude/settings.json differs from the team folder’s',
    options: [
      { key: '1', label: 'No, exit' },
      { key: '2', label: 'Yes, I trust this folder' },
    ],
  }
  const { id } = addDaemon()
  const Wrapper = wrapper()
  render(
    <Wrapper>
      <PendingActionCard daemonId={id} sessionId="s1" pending={trust} />
    </Wrapper>,
  )
  expect(screen.getByText('Not trusted for you: .claude/settings.json differs from the team folder’s')).toBeInTheDocument()
  expect(screen.getByRole('button', { name: /Yes, I trust this folder/ })).toBeInTheDocument()
})

it('a free-text async question with a note does not show the waiting-for-choices fallback', () => {
  const question: PendingAction = {
    state: 'needs_answer',
    tool_name: 'request_user_input_async',
    detail: 'Which layer are you sweeping?',
    recommended: null,
    questions: [],
    options: [],
    note: 'Type your answer in the message box and send.',
  }
  const { id } = addDaemon()
  const Wrapper = wrapper()
  render(
    <Wrapper>
      <PendingActionCard daemonId={id} sessionId="s1" pending={question} />
    </Wrapper>,
  )
  expect(screen.getByText('Which layer are you sweeping?')).toBeInTheDocument()
  expect(screen.getByText('Type your answer in the message box and send.')).toBeInTheDocument()
  expect(screen.queryByText(/Waiting for the choices/)).toBeNull()
})
