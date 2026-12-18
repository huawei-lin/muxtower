import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { HttpResponse, http } from 'msw'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { SideChatMessage } from '@/lib/api/types'
import { addDaemon, wrapper } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import { useSideChatStore } from '../store'
import { SideChatButton } from './side-chat-button'
import { SideChatPanel } from './side-chat-panel'

const SESSION_ID = 'sess-1'
const SESSION_KEY = 'd1/sess-1'

function resetStore() {
  useSideChatStore.setState({
    openByKey: {},
    quoteByKey: {},
    draftByKey: {},
    pendingByKey: {},
    failedByKey: {},
    focusTick: 0,
    nextRequestId: 1,
  })
}

beforeEach(() => {
  resetStore()
})

afterEach(() => {
  resetStore()
})

describe('SideChatPanel and SideChatButton', () => {
  it('opens with a selected quote, supports quick prompts and follow-ups, and clears history', async () => {
    const daemon = addDaemon()
    const thread: SideChatMessage[] = []
    const received: { question: string; quote?: string | null }[] = []

    server.use(
      http.get(`${DAEMON_URL}/v1/sessions/${SESSION_ID}/side-chat`, () => HttpResponse.json({ session_id: SESSION_ID, messages: thread })),
      http.post(`${DAEMON_URL}/v1/sessions/${SESSION_ID}/side-chat`, async ({ request }) => {
        const body = (await request.json()) as { question: string; quote?: string | null }
        received.push(body)
        const user_message: SideChatMessage = {
          id: `u_${thread.length + 1}`,
          role: 'user',
          content: body.question,
          quote: body.quote ?? null,
          created_at: '2026-11-02T09:00:00Z',
        }
        const assistant_message: SideChatMessage = {
          id: `a_${thread.length + 2}`,
          role: 'assistant',
          content: `Explained **${body.quote ?? 'the question'}**.`,
          quote: null,
          created_at: '2026-11-02T09:00:01Z',
        }
        thread.push(user_message, assistant_message)
        return HttpResponse.json({ user_message, assistant_message, messages: [...thread] })
      }),
      http.delete(`${DAEMON_URL}/v1/sessions/${SESSION_ID}/side-chat`, () => {
        thread.length = 0
        return new HttpResponse(null, { status: 204 })
      }),
    )

    const Wrapper = wrapper()
    render(
      <Wrapper>
        <SideChatButton daemonId={daemon.id} sessionId={SESSION_ID} sessionKey={SESSION_KEY} size="md" />
        <SideChatPanel daemonId={daemon.id} sessionId={SESSION_ID} sessionKey={SESSION_KEY} enabled />
      </Wrapper>,
    )

    expect(screen.queryByRole('dialog', { name: 'Side chat' })).toBeNull()

    // Opening with a selected excerpt shows the quote card and quick prompt chips.
    useSideChatStore.getState().open(SESSION_KEY, 'idempotency key')
    await screen.findByText('idempotency key')
    expect(screen.getByRole('button', { name: 'Explain' })).toBeInTheDocument()

    // Clicking "Explain" sends the quick prompt along with the selected excerpt.
    fireEvent.click(screen.getByRole('button', { name: 'Explain' }))
    await waitFor(() => expect(received).toHaveLength(1))
    expect(received[0]).toEqual({
      excerpt: false,
      question: 'Explain this clearly in the context of the session.',
      quote: 'idempotency key',
    })
    await screen.findByText(/Explained/)
    expect(document.querySelector('[data-component="side-chat messages"]')).toHaveClass('text-sm')

    // Follow-up question via textarea + Enter.
    const box = screen.getByLabelText('Side chat question')
    fireEvent.change(box, { target: { value: 'Does it expire?' } })
    fireEvent.keyDown(box, { key: 'Enter' })
    await waitFor(() => expect(received).toHaveLength(2))
    expect(received[1]).toEqual({ excerpt: false, question: 'Does it expire?' })
    await screen.findByText('Does it expire?')

    // Closing the panel leaves the button marked as having messages.
    fireEvent.click(screen.getByRole('button', { name: 'Close side chat' }))
    await screen.findByRole('button', { name: 'Open side chat (has messages)' })

    // Reopen via header button and clear the thread.
    fireEvent.click(screen.getByRole('button', { name: 'Open side chat (has messages)' }))
    fireEvent.click(await screen.findByRole('button', { name: 'New side chat' }))
    await screen.findByText('Ask on the side')
  })

  it.each(['Retry', 'Ask with recent excerpt instead'])('waits for an explicit %s after failure', async (action) => {
    const daemon = addDaemon()
    const failOnce = vi.fn().mockReturnValueOnce(true).mockReturnValue(false)

    server.use(
      http.get(`${DAEMON_URL}/v1/sessions/${SESSION_ID}/side-chat`, () => HttpResponse.json({ session_id: SESSION_ID, messages: [] })),
      http.post(`${DAEMON_URL}/v1/sessions/${SESSION_ID}/side-chat`, async ({ request }) => {
        const first = failOnce()
        expect(((await request.clone().json()) as { excerpt: boolean }).excerpt).toBe(!first && action !== 'Retry')
        if (first) return HttpResponse.json({ detail: 'side chat timed out' }, { status: 503 })
        const body = (await request.json()) as { question: string; quote?: string | null }
        const user_message: SideChatMessage = {
          id: 'u_1',
          role: 'user',
          content: body.question,
          quote: body.quote ?? null,
          created_at: '2026-11-02T09:00:00Z',
        }
        const assistant_message: SideChatMessage = {
          id: 'a_1',
          role: 'assistant',
          content: 'Recovered reply.',
          quote: null,
          created_at: '2026-11-02T09:00:01Z',
        }
        return HttpResponse.json({ user_message, assistant_message, messages: [user_message, assistant_message] })
      }),
    )

    useSideChatStore.getState().open(SESSION_KEY, 'backoff')
    const Wrapper = wrapper()
    render(
      <Wrapper>
        <SideChatPanel daemonId={daemon.id} sessionId={SESSION_ID} sessionKey={SESSION_KEY} enabled />
      </Wrapper>,
    )

    fireEvent.click(await screen.findByRole('button', { name: 'Why?' }))
    await screen.findByText('side chat timed out')

    expect(failOnce).toHaveBeenCalledTimes(1)
    fireEvent.click(screen.getByRole('button', { name: action }))
    await screen.findByText('Recovered reply.')
  })
})
