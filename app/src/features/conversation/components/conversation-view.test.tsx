import { fireEvent, render, screen } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { expect, it, vi } from 'vitest'
import type { ShownOutgoing } from '@/lib/outbox'
import { addDaemon, wrapper } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import { ConversationView } from './conversation-view'

const outgoing = (id: string, text: string, state: ShownOutgoing['state']): ShownOutgoing => ({
  id, text, state, sentAt: 0, afterSeq: 1, sending: state === 'sending',
}) // prettier-ignore

it('shows what was sent and is not in the conversation yet at its end, and lets an unconfirmed one go', () => {
  const dismiss = vi.fn()
  render(
    <ConversationView
      items={[{ seq: 1, kind: 'reply', text: 'Which day?' }]}
      pending={[outgoing('a', 'Friday', 'sending'), outgoing('b', 'or Saturday', 'unconfirmed')]}
      onDismiss={dismiss}
    />,
  )
  const log = screen.getByRole('log', { name: 'Conversation' })
  expect(log.textContent).toMatch(/Which day\?.*Friday.*Sending.*or Saturday.*not in the conversation yet/)
  expect(log.querySelectorAll('[data-outgoing]')).toHaveLength(2)
  fireEvent.click(screen.getByRole('button', { name: 'Dismiss' }))
  expect(dismiss).toHaveBeenCalledWith('b')
})

it('says a message is queued while the agent works, and offers to send again one that did not go in', () => {
  const resend = vi.fn()
  const dismiss = vi.fn()
  render(
    <ConversationView
      items={[{ seq: 1, kind: 'reply', text: 'Running the tests.' }]}
      pending={[outgoing('a', 'then deploy', 'queued'), outgoing('b', 'and tag it', 'undelivered')]}
      onDismiss={dismiss}
      onResend={resend}
    />,
  )
  const log = screen.getByRole('log', { name: 'Conversation' })
  expect(log.textContent).toMatch(/then deploy.*Queued · goes in after the agent’s current step.*and tag it.*Not delivered/)
  expect(screen.getAllByRole('button', { name: 'Dismiss' })).toHaveLength(1) // not the queued one
  fireEvent.click(screen.getByRole('button', { name: 'Resend' }))
  expect(resend).toHaveBeenCalledWith(expect.objectContaining({ id: 'b', text: 'and tag it' }))
})

it('offers to send queued messages now under the last of them, and nowhere when none is queued', () => {
  const items = [{ seq: 1, kind: 'reply' as const, text: 'Running the tests.' }]
  const queued = { note: null, action: <button type="button">Send now</button>, detail: <p>Cuts in now</p> }
  const two = [outgoing('a', 'then deploy', 'queued'), outgoing('b', 'and tag it', 'queued')]
  const { rerender } = render(<ConversationView items={items} pending={two} queued={queued} />)
  const sent = document.querySelectorAll('[data-outgoing]')
  expect(sent[0]!.textContent).not.toContain('Send now')
  expect(sent[1]!.textContent).toMatch(/and tag it.*Queued.*Send now.*Cuts in now/)
  rerender(<ConversationView items={items} pending={two} queued={{ ...queued, note: 'Still queued: the agent did not take it' }} />)
  expect(screen.getByRole('status').textContent).toContain('Still queued: the agent did not take it')
  rerender(<ConversationView items={items} pending={[outgoing('a', 'then deploy', 'waiting')]} queued={queued} />)
  expect(screen.queryByRole('button', { name: 'Send now' })).toBeNull()
})

it("offers the agent's next step as buttons that send its replies, until something is on its way", () => {
  const reply = vi.fn()
  const items = [
    { seq: 1, kind: 'next_step' as const, text: 'Read the take-home.', ask: 'Start on it?', status: 'pending' as const,
      actions: [{ label: 'Start', message: 'Start on a branch.' }, { label: 'Not now', message: 'Not now.' }] },
    { seq: 2, kind: 'reply' as const, text: 'Done reading.' },
  ] // prettier-ignore
  const { rerender } = render(<ConversationView items={items} onReply={reply} />)
  const card = screen.getByRole('region', { name: 'Next step' })
  expect(card.textContent).toMatch(/Read the take-home\..*Start on it\?/)
  fireEvent.click(screen.getByRole('button', { name: 'Start' }))
  expect(reply).toHaveBeenCalledWith('Start on a branch.')
  rerender(<ConversationView items={items} onReply={reply} pending={[outgoing('a', 'Start on a branch.', 'sending')]} />)
  expect(screen.queryByRole('region', { name: 'Next step' })).toBeNull()
})

it('shows the images items show under them, a tool run’s even while it is folded', async () => {
  URL.createObjectURL = vi.fn(() => 'blob:shot')
  URL.revokeObjectURL = vi.fn()
  const daemon = addDaemon()
  server.use(
    http.get(
      `${DAEMON_URL}/v1/sessions/s1/image`,
      () => new HttpResponse(new Uint8Array([137, 80, 78, 71]), { headers: { 'content-type': 'image/png' } }),
    ),
  )
  const items = [
    { seq: 1, kind: 'tool' as const, tool_name: 'SendUserFile', text: '{"files": ["/srv/a.png"]}', images: ['/srv/a.png'] },
    { seq: 2, kind: 'reply' as const, text: 'Before and after: /srv/b.png', images: ['/srv/b.png'] },
  ] // prettier-ignore
  render(<ConversationView items={items} source={{ daemonId: daemon.id, sessionId: 's1' }} />, { wrapper: wrapper() })
  expect(await screen.findByRole('img', { name: 'a.png' })).toBeTruthy()
  expect(await screen.findByRole('img', { name: 'b.png' })).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: /a\.png/ }))
  expect(await screen.findByRole('dialog', { name: 'a.png' })).toBeTruthy()
})

it('says a message held for a dialog goes in when the session is back at its prompt', () => {
  render(<ConversationView items={[]} pending={[outgoing('a', 'also do X', 'held')]} sessionName="api-fix" onDismiss={vi.fn()} />)
  expect(screen.getByRole('log', { name: 'Conversation' }).textContent).toMatch(
    /also do X.*Waiting · goes in when api-fix is back at its prompt/,
  )
  expect(screen.queryByRole('button', { name: 'Dismiss' })).toBeNull() // the hub types it in anyway
})

it('hides standalone reply thinking by default and expands it as Markdown on click', () => {
  const items = [{ seq: 1, kind: 'reply' as const, text: 'Here is the result.', thinking: 'Consider **option A** first.' }]
  render(<ConversationView items={items} />)
  expect(screen.queryByText('option A')).toBeNull()
  const toggle = screen.getByRole('button', { name: 'Thought' })
  expect(toggle).toHaveAttribute('aria-expanded', 'false')
  fireEvent.click(toggle)
  expect(toggle).toHaveAttribute('aria-expanded', 'true')
  expect(screen.getByText('option A').tagName).toBe('STRONG')
  expect(screen.getByText('Here is the result.')).toBeInTheDocument()
})

it('folds preceding tools and final reply thinking into one collapsed summary above the answer', () => {
  const items = [
    { seq: 1, kind: 'tool' as const, tool_name: 'Bash', text: 'pytest', thinking: 'Run tests first.', status: 'done' as const },
    { seq: 2, kind: 'reply' as const, text: 'Here is the result.', thinking: 'Consider **option A** first.' },
  ]
  render(<ConversationView items={items} />)
  expect(screen.queryByText('Run tests first.')).toBeNull()
  expect(screen.queryByText('option A')).toBeNull()
  expect(screen.queryByRole('button', { name: 'Thought' })).toBeNull()
  const toggle = screen.getByRole('button', { name: /Ran pytest/ })
  expect(toggle).toHaveAttribute('aria-expanded', 'false')
  fireEvent.click(toggle)
  expect(toggle).toHaveAttribute('aria-expanded', 'true')
  expect(screen.getByText('Run tests first.')).toBeInTheDocument()
  expect(screen.getByText('option A').tagName).toBe('STRONG')
  expect(screen.getByText('Here is the result.')).toBeInTheDocument()
})

it('keeps thinking and tool work collapsed while busy unless clicked, and never hides reply prose', () => {
  const prompt = { seq: 1, kind: 'prompt' as const, text: 'Compare the training loss' }
  const runningTool = {
    seq: 2,
    kind: 'tool' as const,
    tool_name: 'Read',
    text: '/repo/train.log',
    thinking: 'Inspect the loss curve.',
    status: 'running' as const,
  }
  const doneTool = { ...runningTool, status: 'done' as const }
  const mainAnswer = {
    seq: 3,
    kind: 'reply' as const,
    text: 'Loss dropped by half compared to the previous run.',
    thinking: 'Compare epoch 1 metrics carefully.',
  }
  const followUpTool = {
    seq: 4,
    kind: 'tool' as const,
    tool_name: 'schedule',
    text: 'Check again in 30m',
    status: 'done' as const,
  }
  const closingNote = {
    seq: 5,
    kind: 'reply' as const,
    text: 'Scheduled a follow-up check in 30 minutes.',
  }

  // While working: trailing tool run stays collapsed (never auto-expands).
  const { rerender } = render(<ConversationView items={[prompt, runningTool]} working />)
  expect(screen.queryByText('Inspect the loss curve.')).toBeNull()
  expect(screen.queryByText('/repo/train.log')).toBeNull()
  expect(screen.getByRole('button', { name: /Read train\.log/ })).toHaveAttribute('aria-expanded', 'false')

  // After a substantive answer followed by a bookkeeping tool and short closing reply:
  // BOTH replies stay directly visible while tools and thinking remain collapsed until clicked.
  rerender(<ConversationView items={[prompt, doneTool, mainAnswer, followUpTool, closingNote]} working={false} />)
  expect(screen.getByText('Loss dropped by half compared to the previous run.')).toBeInTheDocument()
  expect(screen.getByText('Scheduled a follow-up check in 30 minutes.')).toBeInTheDocument()
  expect(screen.queryByText('Inspect the loss curve.')).toBeNull()
  expect(screen.queryByText('/repo/train.log')).toBeNull()
  expect(screen.queryByText('Compare epoch 1 metrics carefully.')).toBeNull()
  expect(screen.queryByRole('button', { name: 'Thought' })).toBeNull()

  // Clicking the collapsed tool run expands both the tool call and the absorbed thinking for the reply after it.
  fireEvent.click(screen.getByRole('button', { name: /Read train\.log/ }))
  expect(screen.getByText('Inspect the loss curve.')).toBeInTheDocument()
  expect(screen.getByText('Compare epoch 1 metrics carefully.')).toBeInTheDocument()
})

it('shows running background tasks from the terminal status area at the bottom of the conversation', () => {
  const items = [{ seq: 1, kind: 'reply' as const, text: 'Started the checks.' }]
  const { rerender } = render(
    <ConversationView items={items} backgroundTasks={['[10:08:47] for host in workers... running', '[10:05:45] 16m timer running']} />,
  )
  const status = screen.getByRole('status', { name: 'Running in background' })
  expect(status.textContent).toContain('[10:08:47] for host in workers... running')
  expect(status.textContent).toContain('[10:05:45] 16m timer running')
  rerender(<ConversationView items={items} backgroundTasks={[]} />)
  expect(screen.queryByRole('status', { name: 'Running in background' })).toBeNull()
})

it('shows pending thumbnails for image-only and image+text outgoing messages while queued', () => {
  URL.createObjectURL = vi.fn(() => 'blob:pending-img')
  URL.revokeObjectURL = vi.fn()
  const img = { id: 'p1', blob: new Blob(['png'], { type: 'image/png' }), type: 'image/png' as const }
  render(
    <ConversationView
      items={[]}
      pending={[
        { id: 'o1', text: '', images: [img], sentAt: 0, afterSeq: 0, sending: false, queued: true, state: 'queued' },
        { id: 'o2', text: 'check this', images: [img], sentAt: 0, afterSeq: 0, sending: false, queued: true, state: 'queued' },
      ]}
    />,
  )
  expect(screen.getAllByRole('img', { name: 'Picture 1' })).toHaveLength(2)
  expect(screen.getByText('check this')).toBeInTheDocument()
  expect(screen.getAllByText(/Queued · goes in after/)).toHaveLength(2)
})

it('aligns goal and timer text without icons and clears both when the session changes', () => {
  const items = [{ seq: 1, kind: 'reply' as const, text: 'Started.' }]
  const timer = '[10:05:45] 16m timer running'
  const { rerender } = render(<ConversationView items={items} goal="检查“构建” 🛠️" backgroundTasks={[timer, '1 cron job']} />)
  const strip = screen.getByRole('status', { name: 'Running in background' })
  expect(strip.textContent).toContain('Goal · 检查“构建” 🛠️')
  expect(strip.textContent).toContain(timer)
  expect(strip.querySelector('svg')).toBeNull()
  rerender(<ConversationView items={items} backgroundTasks={['1 shell', '2 timers running']} />)
  expect(strip.querySelectorAll('svg')).toHaveLength(1)
  rerender(<ConversationView items={items} goal="Paused" />)
  expect(strip.textContent).toBe('Goal · Paused')
  rerender(<ConversationView items={items} />)
  expect(screen.queryByRole('status', { name: 'Running in background' })).toBeNull()
})
