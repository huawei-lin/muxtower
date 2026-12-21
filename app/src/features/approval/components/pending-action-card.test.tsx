import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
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

describe('a usage limit the agent shows', () => {
  const NOW = Date.parse('2026-12-20T20:11:00Z')
  const quota: PendingAction = {
    state: 'needs_answer',
    kind: 'dialog',
    detail: 'Quota limit reached  (Example Starter Quota)',
    tool_name: null,
    recommended: null,
    questions: [],
    options: [
      { key: '1', label: 'Upgrade your plan · Higher rate limits and faster quota refreshes' },
      { key: '2', label: 'Switch model · Continue with another available model (/model)' },
      { key: '3', label: 'Not now · Wait until quota resets Dec 21 at 10:11 PM' },
    ],
  }

  beforeEach(() => {
    vi.useFakeTimers({ toFake: ['Date'] })
    vi.setSystemTime(NOW)
  })
  afterEach(() => vi.useRealTimers())

  function show(pending: PendingAction) {
    const { id } = addDaemon()
    const Wrapper = wrapper()
    render(
      <Wrapper>
        <PendingActionCard daemonId={id} sessionId="s1" pending={pending} agent="Antigravity CLI" />
      </Wrapper>,
    )
  }

  it('says when it resets, under its three choices, none recommended', () => {
    show({ ...quota, resets_at: new Date(NOW + 2 * 3_600_000).toISOString() })
    expect(screen.getByText(/^Resets in 2h 00m · /)).toBeInTheDocument()
    for (const label of ['Upgrade your plan', 'Switch model', 'Not now'])
      expect(screen.getByRole('button', { name: new RegExp(`^${label} · `) })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /^Upgrade/ })?.querySelector('svg')).toBeNull()
  })

  it('the banner alone (an error, no choices): its message and when it resets', () => {
    const banner = "You've reached your Example Starter Quota quota limit. Resets Dec 21 at 10:11 PM."
    show({ ...quota, state: 'error', kind: null, options: [], detail: banner, resets_at: new Date(NOW + 90 * 60_000).toISOString() })
    expect(screen.getByText(banner)).toBeInTheDocument()
    expect(screen.getByText(/^Resets in 1h 30m · /)).toBeInTheDocument()
  })

  it('says nothing when the reset is not said, from an older daemon, or has passed', () => {
    show(quota)
    show({ ...quota, resets_at: null })
    show({ ...quota, resets_at: new Date(NOW - 60_000).toISOString() })
    show({ ...quota, resets_at: 'not a time' })
    expect(screen.queryByText(/^Resets in/)).toBeNull()
  })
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
