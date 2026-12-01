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

it('shows a message’s whole time on a tap, read with it, and puts it away on Escape or a tap elsewhere', () => {
  render(<ConversationView items={ITEMS} />)
  expect(screen.queryByRole('tooltip')).toBeNull()
  fireEvent.click(screen.getByText('Three parts, in this order.'))
  const card = screen.getByRole('tooltip')
  expect(card).toHaveTextContent('Mon, Nov 30, 2026, 21:16:00')
  expect(within(card).getByText(/21:16:00/).closest('time')).toHaveAttribute('dateTime', ITEMS[1].at!)
  expect(message('Three parts, in this order.')).toHaveAttribute('aria-describedby', card.id)

  fireEvent.keyDown(document, { key: 'Escape' })
  expect(screen.queryByRole('tooltip')).toBeNull()
  expect(message('Three parts, in this order.')).not.toHaveAttribute('aria-describedby')

  fireEvent.click(screen.getByText('Write it up.'))
  expect(screen.getByRole('tooltip')).toHaveTextContent('21:48:00')
  fireEvent.pointerDown(document.body)
  expect(screen.queryByRole('tooltip')).toBeNull()
})

it('a second tap on the message puts it away; a message without a time has none', () => {
  render(<ConversationView items={ITEMS} />)
  fireEvent.click(screen.getByText('Plan the launch.'))
  expect(screen.getByRole('tooltip')).toHaveTextContent('21:14:00')
  fireEvent.pointerDown(screen.getByText('Plan the launch.'))
  fireEvent.click(screen.getByText('Plan the launch.'))
  expect(screen.queryByRole('tooltip')).toBeNull()
  fireEvent.click(screen.getByText('No time on this one.'))
  expect(screen.queryByRole('tooltip')).toBeNull()
})

it('shows it when a mouse rests on a message, and puts it away when the mouse leaves', () => {
  render(<ConversationView items={ITEMS} />)
  fireEvent.pointerOver(screen.getByText('Three parts, in this order.'), { pointerType: 'mouse' })
  expect(screen.queryByRole('tooltip')).toBeNull() // not while the mouse only passes
  act(() => vi.advanceTimersByTime(400))
  expect(screen.getByRole('tooltip')).toHaveTextContent('21:16:00')
  fireEvent.pointerDown(screen.getByText('Three parts, in this order.'), { pointerType: 'mouse' })
  fireEvent.click(screen.getByText('Three parts, in this order.')) // a click is not a tap
  expect(screen.getByRole('tooltip')).toBeInTheDocument()
  fireEvent.pointerLeave(log(), { pointerType: 'mouse' })
  expect(screen.queryByRole('tooltip')).toBeNull()
})
