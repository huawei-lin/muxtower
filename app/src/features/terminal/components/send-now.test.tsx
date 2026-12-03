import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { addDaemon, wrapper } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import { TAKE_MS, useSendNow } from '../hooks/use-send-now'
import { SendNowButton } from './send-now'

beforeEach(() => vi.useFakeTimers({ shouldAdvanceTime: true }))
afterEach(() => vi.useRealTimers())

function Queue({ daemonId, offered }: { daemonId: string; offered: boolean }) {
  const now = useSendNow(daemonId, 's1', offered)
  return (
    <>
      <p role="status">{now.note}</p>
      <SendNowButton now={now} />
    </>
  )
}

function show(status = 204) {
  const asked = vi.fn()
  server.use(
    http.post(`${DAEMON_URL}/v1/sessions/s1/send-now`, () => {
      asked()
      return status === 204
        ? new HttpResponse(null, { status })
        : HttpResponse.json({ detail: 'no message is queued any more' }, { status })
    }),
  )
  const { id } = addDaemon()
  const view = render(<Queue daemonId={id} offered />, { wrapper: wrapper() })
  return { asked, offer: (offered: boolean) => view.rerender(<Queue daemonId={id} offered={offered} />) }
}

const button = () => screen.queryByRole('button', { name: 'Send now' })
const note = () => screen.getByRole('status').textContent

it('is there only while the session says a queued message can be sent now', () => {
  const { offer } = show()
  expect(button()).not.toBeNull()
  offer(false) // nothing queued, or an agent that has no such keys
  expect(screen.queryByRole('button')).toBeNull()
})

it('sends once, and says nothing more once the queue is empty', async () => {
  const { asked, offer } = show()
  fireEvent.click(button()!)
  await waitFor(() => expect(asked).toHaveBeenCalledTimes(1))
  expect(screen.getByRole('button', { name: 'Sending…' })).toHaveProperty('disabled', true)
  offer(false)
  await act(() => vi.advanceTimersByTimeAsync(TAKE_MS * 2))
  expect(note()).toBe('')
  offer(true) // another message, queued later
  expect(button()).not.toBeNull()
  expect(asked).toHaveBeenCalledTimes(1)
})

it('says so when the message is still queued after a few seconds, and tries again only when asked', async () => {
  const { asked } = show()
  fireEvent.click(button()!)
  await waitFor(() => expect(asked).toHaveBeenCalledTimes(1))
  await act(() => vi.advanceTimersByTimeAsync(TAKE_MS + 100))
  expect(note()).toBe('Still queued: the agent did not take it')
  await act(() => vi.advanceTimersByTimeAsync(TAKE_MS * 5))
  expect(asked).toHaveBeenCalledTimes(1)
  fireEvent.click(button()!)
  await waitFor(() => expect(asked).toHaveBeenCalledTimes(2))
})

it('says for a moment why the daemon refused', async () => {
  show(409)
  fireEvent.click(button()!)
  await waitFor(() => expect(note()).toBe('Not sent now: no message is queued any more'))
  await act(() => vi.advanceTimersByTimeAsync(TAKE_MS + 100))
  expect(note()).toBe('')
})
