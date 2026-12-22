import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { PendingAction } from '@/lib/api/types'
import { addDaemon, wrapper } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import { PendingActionCard } from './pending-action-card'
import { QuickApproval } from './quick-approval'
import { promptArmed } from '@/test/prompt-armed'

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
    expect(screen.queryByRole('button')).toBeNull() // nothing to choose, nothing to deny
    expect(screen.queryByText(/Waiting for the choices/)).toBeNull()
  })

  it('a failed turn offers Try again, and says what it did', async () => {
    let held = true
    server.use(http.post(`${DAEMON_URL}/v1/sessions/s1/retry`, () => HttpResponse.json({ held })))
    const failed = { ...quota, state: 'error', kind: null, options: [], detail: 'Slow down.' } as PendingAction
    show({ ...failed, error: { kind: 'rate_limited', since: new Date(NOW).toISOString() } })
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }))
    expect(await screen.findByText('The next one waiting goes once its message box is empty.')).toBeInTheDocument()
    held = false
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }))
    expect(await screen.findByText(/^Nothing is waiting for it/)).toBeInTheDocument()
  })

  it('says nothing when the reset is not said, from an older daemon, or has passed', () => {
    show(quota)
    show({ ...quota, resets_at: null })
    show({ ...quota, resets_at: new Date(NOW - 60_000).toISOString() })
    show({ ...quota, resets_at: 'not a time' })
    expect(screen.queryByText(/^Resets in/)).toBeNull()
  })
})

describe('docked (headed, by number)', () => {
  afterEach(() => vi.restoreAllMocks())
  const tool: PendingAction = {
    state: 'needs_permission',
    request_id: 'r1',
    tool_name: 'Bash',
    detail: 'npm test -- payments',
    recommended: '1',
    questions: [],
    options: [
      { key: '1', label: 'Yes' },
      { key: '2', label: "Yes, and don't ask again for npm test commands" },
      { key: '3', label: 'No, and tell Claude what to do differently' },
    ],
  }

  it('numbers its options, and a digit from the page picks one; the line above names the tool, so it does not', async () => {
    const picked: unknown[] = []
    server.use(
      http.post(`${DAEMON_URL}/v1/sessions/s1/approve`, async ({ request }) => {
        picked.push(await request.json())
        return HttpResponse.json({ session_id: 's1', state: 'busy', option: '2' })
      }),
      http.get(`${DAEMON_URL}/v1/sessions`, () => HttpResponse.json([])),
    )
    const { id } = addDaemon()
    const Wrapper = wrapper()
    render(
      <Wrapper>
        <PendingActionCard daemonId={id} sessionId="s1" pending={tool} headed byNumber />
      </Wrapper>,
    )
    expect(screen.queryByText('Bash')).toBeNull()
    expect(screen.getByRole('button', { name: /^Yes, and don't ask again/ }).getAttribute('aria-keyshortcuts')).toBe('2')
    fireEvent.keyDown(document.body, { key: '2' }) // as it appears: meant for what was there before
    promptArmed()
    fireEvent.keyDown(document.body, { key: '4' }) // no fourth option
    fireEvent.keyDown(document.body, { key: '2' })
    await waitFor(() => expect(picked).toEqual([{ option: '2', expected: 'r1' }]))
  })

  it('without byNumber, a digit does nothing', () => {
    const { id } = addDaemon()
    const Wrapper = wrapper()
    const approve = vi.fn()
    server.use(http.post(`${DAEMON_URL}/v1/sessions/s1/approve`, () => (approve(), HttpResponse.json({}))))
    render(
      <Wrapper>
        <PendingActionCard daemonId={id} sessionId="s1" pending={tool} />
      </Wrapper>,
    )
    expect(screen.getByText('Bash')).toBeInTheDocument()
    promptArmed()
    fireEvent.keyDown(document.body, { key: '1' })
    expect(approve).not.toHaveBeenCalled()
  })
})

describe('the way out: beside Next or Submit, else a row of its own under the options', () => {
  const question = (label: string, multi = false) => ({
    question: `${label}?`, header: label, multi_select: multi, free_text: false, options: [{ label: 'Small' }, { label: 'Large' }],
  }) // prettier-ignore
  const base: PendingAction = {
    state: 'needs_answer',
    request_id: 'r1',
    tool_name: 'AskUserQuestion',
    recommended: null,
    questions: [],
    options: [],
  }
  const permission: PendingAction = {
    ...base,
    state: 'needs_permission',
    tool_name: 'Bash',
    recommended: '1',
    options: [
      { key: '1', label: 'Yes' },
      { key: '2', label: 'No, and say why' },
    ],
  }

  it.each<[string, PendingAction, string, RegExp, 'beside' | 'under']>([
    ['a permission', permission, 'Deny', /^No, and say why$/, 'under'],
    ['one question', { ...base, questions: [question('Size')] }, 'Cancel', /^Large$/, 'under'],
    [
      'a question read off the screen (its choices, no hook data)',
      { ...permission, state: 'needs_answer', tool_name: null },
      'Cancel',
      /^No, and say why$/,
      'under',
    ],
    ['one question, any answers', { ...base, questions: [question('Size', true)] }, 'Cancel', /^Submit answers$/, 'beside'],
    ['several questions', { ...base, questions: [question('Size'), question('Fruit')] }, 'Cancel', /^Next$/, 'beside'],
  ])('%s', async (_, pending, name, other, where) => {
    const denied: unknown[] = []
    server.use(
      http.post(`${DAEMON_URL}/v1/sessions/s1/deny`, async ({ request }) => {
        denied.push(await request.json())
        return HttpResponse.json({ session_id: 's1', state: 'busy', option: null })
      }),
      http.get(`${DAEMON_URL}/v1/sessions`, () => HttpResponse.json([])),
    )
    const { id } = addDaemon()
    const Wrapper = wrapper()
    render(
      <Wrapper>
        <PendingActionCard daemonId={id} sessionId="s1" pending={pending} headed byNumber />
      </Wrapper>,
    )
    const out = screen.getByRole('button', { name }) // its whole name: what it does is said apart, in its tooltip
    expect(out).toHaveAccessibleDescription(name === 'Deny' ? 'Refuses it' : 'Leaves it unanswered')
    const near = screen.getByRole('button', { name: other })
    expect(out.parentElement).toBe(near.parentElement)
    if (where === 'under') {
      expect(near.nextElementSibling).toBe(out) // the last row
      expect(out).not.toHaveAttribute('aria-keyshortcuts') // no option: no number picks it
      expect(out.textContent).toBe(name)
    }
    promptArmed()
    fireEvent.keyDown(document.body, { key: 'Escape' }) // a stray Esc on the page answers nothing
    fireEvent.click(out)
    await waitFor(() => expect(denied).toEqual([{ expected: 'r1' }]))
  })

  it('on the review of several questions, beside Submit answers', () => {
    const { id } = addDaemon()
    const Wrapper = wrapper()
    render(
      <Wrapper>
        <PendingActionCard daemonId={id} sessionId="s1" pending={{ ...base, questions: [question('Size'), question('Fruit')] }} headed />
      </Wrapper>,
    )
    fireEvent.click(screen.getByRole('radio', { name: 'Submit' }))
    const submit = screen.getByRole('button', { name: 'Submit answers' })
    expect(screen.getByRole('button', { name: 'Cancel' }).parentElement).toBe(submit.parentElement)
  })

  it('with nothing to pick, on the line that says so', () => {
    const { id } = addDaemon()
    const Wrapper = wrapper()
    render(
      <Wrapper>
        <PendingActionCard daemonId={id} sessionId="s1" pending={{ ...base, takes_text: true }} headed />
      </Wrapper>,
    )
    const line = screen.getByText('Type your answer in the message box and send')
    expect(screen.getByRole('button', { name: 'Cancel' }).parentElement).toBe(line.parentElement)
  })
})
