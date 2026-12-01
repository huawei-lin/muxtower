import { act, fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { ConversationItem } from '@/lib/api/types'
import { ConversationView } from './conversation-view'

const local = (d: number, h: number, mi: number) => new Date(2026, 10, d, h, mi).toISOString()
const ITEMS: ConversationItem[] = [
  { seq: 1, kind: 'prompt', text: 'Plan the launch.', at: local(30, 21, 14) },
  { seq: 2, kind: 'reply', text: 'Three parts, in this order.', at: local(30, 21, 16) },
  { seq: 3, kind: 'prompt', text: 'Write it up.', at: local(30, 21, 48) },
  { seq: 4, kind: 'reply', text: 'No time on this one.' },
]

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date', 'setTimeout', 'clearTimeout'] })
  vi.setSystemTime(new Date(2026, 11, 1, 10, 40))
})
afterEach(() => vi.useRealTimers())

const log = () => screen.getByRole('log', { name: 'Conversation' })
const message = (text: string) => screen.getByText(text).closest<HTMLElement>('[data-seq]')!

it('puts the day with its first time before the first message, and a quiet time after a pause', () => {
  render(<ConversationView items={ITEMS} />)
  const dividers = [...log().querySelectorAll('[data-time-divider]')].map((d) => `${d.getAttribute('data-time-divider')} ${d.textContent}`)
  expect(dividers).toEqual(['day Yesterday · 21:14', 'gap 21:48'])
  expect(message('No time on this one.').hasAttribute('data-time')).toBe(false)
})

it('a mark opens in place to the whole time it stands for when a mouse rests on it, and closes as it leaves', () => {
  render(<ConversationView items={ITEMS} />)
  const mark = within(log()).getByText('21:48')
  fireEvent.pointerEnter(mark, { pointerType: 'mouse' })
  act(() => vi.advanceTimersByTime(400))
  expect(mark).toHaveTextContent('Mon, Nov 30, 2026, 21:48:00')
  expect(screen.queryByRole('tooltip')).toBeNull() // no card: the mark itself
  fireEvent.pointerLeave(mark, { pointerType: 'mouse' })
  expect(mark).toHaveTextContent(/^21:48$/)
})

it('a mouse resting on a message shows nothing', () => {
  render(<ConversationView items={ITEMS} />)
  fireEvent.pointerOver(screen.getByText('Three parts, in this order.'), { pointerType: 'mouse' })
  act(() => vi.advanceTimersByTime(2000))
  expect(screen.queryByRole('tooltip')).toBeNull()
})

it('a click on a message without a mark of its own shows its whole time, read with it; Escape, a press elsewhere or a second click put it away', () => {
  render(<ConversationView items={ITEMS} />)
  fireEvent.pointerDown(screen.getByText('Three parts, in this order.'), { pointerType: 'mouse' })
  fireEvent.click(screen.getByText('Three parts, in this order.'))
  const card = screen.getByRole('tooltip')
  expect(card).toHaveTextContent('Mon, Nov 30, 2026, 21:16:00')
  expect(
    within(card)
      .getByText(/21:16:00/)
      .closest('time'),
  ).toHaveAttribute('dateTime', ITEMS[1].at!)
  expect(message('Three parts, in this order.')).toHaveAttribute('aria-describedby', card.id)
  expect(message('Three parts, in this order.').contains(card)).toBe(false) // outside the message

  fireEvent.keyDown(document, { key: 'Escape' })
  expect(screen.queryByRole('tooltip')).toBeNull()
  expect(message('Three parts, in this order.')).not.toHaveAttribute('aria-describedby')

  fireEvent.click(screen.getByText('Three parts, in this order.'))
  fireEvent.pointerDown(document.body)
  expect(screen.queryByRole('tooltip')).toBeNull()

  fireEvent.click(screen.getByText('Three parts, in this order.'))
  fireEvent.pointerDown(screen.getByText('Three parts, in this order.'))
  fireEvent.click(screen.getByText('Three parts, in this order.'))
  expect(screen.queryByRole('tooltip')).toBeNull()
})

it('a message with a mark, or without a time, takes no click for it: its mark shows its time', () => {
  render(<ConversationView items={ITEMS} />)
  fireEvent.click(screen.getByText('Plan the launch.'))
  fireEvent.click(screen.getByText('No time on this one.'))
  expect(screen.queryByRole('tooltip')).toBeNull()
})
