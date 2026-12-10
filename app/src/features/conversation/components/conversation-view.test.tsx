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

it('keeps thinking and tool work collapsed while busy unless clicked, and collapses everything into one summary above the final reply', () => {
  const prompt = { seq: 1, kind: 'prompt' as const, text: 'Explain the model' }
  const note = { seq: 2, kind: 'reply' as const, text: 'Checking the source files first.\nDetails here.' }
  const runningTool = {
    seq: 3,
    kind: 'tool' as const,
    tool_name: 'Read',
    text: '/repo/model.py',
    thinking: 'Inspect the potential head.',
    status: 'running' as const,
  }
  const doneTool = { ...runningTool, status: 'done' as const }
  const finalReply = {
    seq: 4,
    kind: 'reply' as const,
    text: 'Final summary ready.',
    thinking: 'Summarize the findings concisely.',
  }

  // While working: trailing tool run stays collapsed (never auto-expands).
  const { rerender } = render(<ConversationView items={[prompt, runningTool]} working />)
  expect(screen.queryByText('Inspect the potential head.')).toBeNull()
  expect(screen.queryByText('/repo/model.py')).toBeNull()
  expect(screen.getByRole('button', { name: /Read model\.py/ })).toHaveAttribute('aria-expanded', 'false')

  // Multi-step work in progress: progress note and running tool stay collapsed in one summary row unless clicked.
  rerender(<ConversationView items={[prompt, note, runningTool]} working />)
  expect(screen.queryByText(/Details here\./)).toBeNull()
  expect(screen.queryByText('Inspect the potential head.')).toBeNull()
  expect(screen.queryByText('/repo/model.py')).toBeNull()
  expect(screen.getByRole('button', { name: /Read model\.py, 1 update/ })).toHaveAttribute('aria-expanded', 'false')

  // Once the final reply arrives: all intermediate steps and final thinking stay collapsed in ONE quiet summary above the answer.
  rerender(<ConversationView items={[prompt, note, doneTool, finalReply]} working={false} />)
  expect(screen.getByText('Final summary ready.')).toBeInTheDocument()
  expect(screen.queryByText(/Details here\./)).toBeNull()
  expect(screen.queryByText('Inspect the potential head.')).toBeNull()
  expect(screen.queryByText('/repo/model.py')).toBeNull()
  expect(screen.queryByText('Summarize the findings concisely.')).toBeNull()
  expect(screen.queryByRole('button', { name: 'Thought' })).toBeNull()

  // Clicking the single collapsed summary row expands the intermediate steps and absorbed thought inside.
  fireEvent.click(screen.getByRole('button', { name: /Read model\.py, 1 update/ }))
  expect(screen.getByText(/Details here\./)).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Thought' }))
  expect(screen.getByText('Summarize the findings concisely.')).toBeInTheDocument()
})
