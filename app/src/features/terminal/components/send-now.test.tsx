import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { Session } from '@/lib/api/types'
import { addDaemon, wrapper } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import { TAKE_MS, useSendNow } from '../hooks/use-send-now'
import { CUTS_IN, SendNowButton, SendNowChip, SendNowLine, SendNowTip } from './send-now'

beforeEach(() => vi.useFakeTimers({ shouldAdvanceTime: true }))
afterEach(() => vi.useRealTimers())

function Queue({ daemonId, queue }: { daemonId: string; queue: Session['queue'] }) {
  const now = useSendNow(daemonId, 's1', queue)
  return (
    <>
      <p role="status">{now.note}</p>
      <SendNowButton now={now} />
      <SendNowLine now={now} />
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
  const view = render(<Queue daemonId={id} queue="ready" />, { wrapper: wrapper() })
  return { asked, offer: (queue: Session['queue']) => view.rerender(<Queue daemonId={id} queue={queue} />) }
}

const button = () => screen.queryByRole('button', { name: 'Send now' })
const note = () => screen.getByRole('status').textContent

it('is there only while the session says a queued message can be sent now', () => {
  const { offer } = show()
  expect(button()).not.toBeNull()
  offer('none') // nothing queued, or an agent that has no such keys
  expect(screen.queryByRole('button')).toBeNull()
})

it('says what sending now does, in words on the page, wherever the button shows', () => {
  const { offer } = show()
  expect(screen.getByText(/a reply being written stops; a running command moves to the background/)).toBeTruthy()
  offer('none')
  expect(screen.queryByText(/Cuts in now/)).toBeNull()
})

it('says to clear the terminal’s input box, in the button’s place, while text is typed there', () => {
  const { offer } = show()
  offer('draft')
  expect(screen.queryByRole('button')).toBeNull()
  expect(screen.getByText('Clear the terminal’s input box to send now.')).toBeTruthy()
  expect(screen.queryByText(/Cuts in now/)).toBeNull()
})

it('never says a message queued after one that went in is still queued', async () => {
  const { asked, offer } = show()
  fireEvent.click(button()!)
  await waitFor(() => expect(asked).toHaveBeenCalledTimes(1))
  await screen.findByRole('button', { name: 'Sending…' })
  offer('none')
  offer('ready') // another message, within the few seconds
  expect(button()).not.toBeNull()
  await act(() => vi.advanceTimersByTimeAsync(TAKE_MS * 2))
  expect(note()).toBe('')
})

it('sends once, and says nothing more once the queue is empty', async () => {
  const { asked, offer } = show()
  fireEvent.click(button()!)
  await waitFor(() => expect(asked).toHaveBeenCalledTimes(1))
  expect(screen.getByRole('button', { name: 'Sending…' })).toHaveProperty('disabled', true)
  offer('none')
  await act(() => vi.advanceTimersByTimeAsync(TAKE_MS * 2))
  expect(note()).toBe('')
  offer('ready') // another message, queued later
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

function Chip({ queue, short }: { queue: Session['queue']; short: boolean }) {
  const now = useSendNow('d', 's1', queue)
  return (
    <>
      <SendNowTip now={now} short={short} />
      <SendNowChip now={now} short={short} />
    </>
  )
}

it('the toolbar chip: its effect in its words where there is room, said to a screen reader on a phone', () => {
  addDaemon()
  const { rerender } = render(<Chip queue="ready" short={false} />, { wrapper: wrapper() })
  expect(screen.getByRole('button', { name: 'Send now · interrupts' })).toHaveAccessibleDescription(CUTS_IN)
  expect(screen.queryByText(/Send now cuts in/)).toBeNull() // no tip where the words say it
  rerender(<Chip queue="ready" short />)
  expect(screen.getByRole('button', { name: 'Send now' })).toHaveAccessibleDescription(CUTS_IN)
  rerender(<Chip queue="draft" short={false} />)
  expect(screen.queryByRole('button')).toBeNull()
  expect(screen.getByText('Queued · clear the terminal input')).toBeTruthy()
  rerender(<Chip queue="none" short={false} />)
  expect(screen.queryByText(/Queued|Send now/)).toBeNull()
})

it('on a phone, says once what Send now does besides, the first time it shows', () => {
  localStorage.clear()
  addDaemon()
  const { unmount } = render(<Chip queue="ready" short />, { wrapper: wrapper() })
  expect(screen.getByText(/Send now cuts in: a reply being written stops/)).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Got it' }))
  expect(screen.queryByText(/Send now cuts in/)).toBeNull()
  unmount()
  render(<Chip queue="ready" short />, { wrapper: wrapper() })
  expect(screen.queryByText(/Send now cuts in/)).toBeNull()
  localStorage.clear()
})
