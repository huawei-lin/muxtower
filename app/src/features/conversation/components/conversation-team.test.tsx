import { act, fireEvent, render, screen } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'
import { threads } from '@/lib/api/conversation'
import type { ConversationItem } from '@/lib/api/types'
import { wrapper } from '@/test/render'
import { useTeamOpen } from '../team-open'
import { ConversationView } from './conversation-view'

const at = '2026-11-16T10:00:00Z'
const task = (seq: number, name: string, words: string): ConversationItem => {
  const head = `[muxtower task from ${name} (reviews) · s-${name}] `
  return { seq, kind: 'prompt', text: head + words, at, team: { via: 'task', name, role: 'reviews', session_id: `s-${name}`, body_at: head.length, kind: 'teammate' } }
} // prettier-ignore
const items: ConversationItem[] = [
  { seq: 1, kind: 'prompt', text: 'Plan the launch', at },
  { seq: 2, kind: 'reply', text: 'Planned.', at },
  task(3, 'docs', 'Review the draft'),
  { seq: 4, kind: 'tool', tool_name: 'Bash', text: 'make check', status: 'done', at },
  task(5, 'docs', 'And check the links'),
  { seq: 6, kind: 'reply', text: 'Reviewed: two fixes, sent back.', at },
]
const source = { daemonId: 'd1', sessionId: 's1' }

beforeEach(() => {
  useTeamOpen.setState({ open: [] })
  threads.clear()
  Element.prototype.scrollTo = vi.fn()
})

it('folds team traffic by default and shows every reply in full', () => {
  render(<ConversationView items={[...items, { seq: 7, kind: 'reply', text: 'Published, too.', at }]} />)
  const header = screen.getByRole('button', { name: /2 messages · docs/ })
  expect(header).toHaveAttribute('aria-expanded', 'false')
  expect(header.textContent).toContain('“Review the draft”')
  expect(screen.getByText('Reviewed: two fixes, sent back.')).toBeInTheDocument()
  expect(screen.getByText('Published, too.')).toBeInTheDocument()
  expect(screen.queryByText('And check the links')).toBeNull()
  expect(screen.getByText('Plan the launch')).toBeInTheDocument()
})

it('opens in order, the teammate named, and closes again from the same row; kept per session', () => {
  const { unmount } = render(<ConversationView items={items} />)
  fireEvent.click(screen.getByRole('button', { name: /^\d messages? · docs/ }))
  const inside = [...document.querySelectorAll('[data-in-group]')].map((e) => e.textContent)
  expect(inside[0]).toMatch(/^docs →Review the draft/)
  expect(inside.slice(1).join('|')).toMatch(/make check|Ran make check/)
  expect(inside.at(-1)).toContain('And check the links')
  // A reply stays outside the opened group.
  expect(screen.getByText('Reviewed: two fixes, sent back.').closest('[data-in-group]')).toBeNull()
  unmount()
  render(<ConversationView items={items} />) // opened again: as left
  expect(screen.getByRole('button', { name: /^\d messages? · docs/ })).toHaveAttribute('aria-expanded', 'true')
  fireEvent.click(screen.getByRole('button', { name: /^\d messages? · docs/ }))
  expect(document.querySelector('[data-in-group]')).toBeNull()
})

it('says a run at the end is in progress while the agent works', () => {
  const working = items.slice(0, 4)
  const { rerender } = render(<ConversationView items={working} working />)
  expect(screen.getByRole('button', { name: /message ·/ }).textContent).toContain('in progress')
  rerender(<ConversationView items={working} working={false} />)
  expect(screen.getByRole('button', { name: /message ·/ }).textContent).not.toContain('in progress')
})

it('a search into a closed group opens it at once, lands on the item, and the reader can close it', () => {
  const scrolled = vi.fn()
  Element.prototype.scrollTo = scrolled
  render(<ConversationView items={items} focus={5} source={source} />, { wrapper: wrapper() })
  const found = document.querySelector('[data-seq="5"]')!
  expect(found).not.toBeNull()
  expect(found.closest('[data-in-group]')).not.toBeNull()
  expect(found.innerHTML).toMatch(/ring-accent/)
  expect(useTeamOpen.getState().open).toEqual(['d1/s1/g3'])
  act(() => void fireEvent.click(screen.getByRole('button', { name: /^\d messages? · docs/ })))
  expect(document.querySelector('[data-seq="5"]')).toBeNull()
})

it("is kept by the agent's conversation: after a /clear, a group at the same seq starts closed", () => {
  threads.set('d1/s1', 'first')
  const { unmount } = render(<ConversationView items={items} source={source} />, { wrapper: wrapper() })
  fireEvent.click(screen.getByRole('button', { name: /^\d messages? · docs/ }))
  expect(useTeamOpen.getState().open).toEqual(['d1/s1/first/g3'])
  unmount()
  threads.set('d1/s1', 'second') // /clear: a new transcript, its seqs from 1 again
  const again = items.map((i) => ({ ...i }))
  const view = render(<ConversationView items={again} source={source} />, { wrapper: wrapper() })
  expect(screen.getByRole('button', { name: /^\d messages? · docs/ })).toHaveAttribute('aria-expanded', 'false')
  view.unmount()
  threads.delete('d1/s1') // a source without threads: no thread in the key
  render(<ConversationView items={items} source={source} focus={5} />, { wrapper: wrapper() })
  expect(useTeamOpen.getState().open).toContain('d1/s1/g3')
})

it('closes only the chosen group from its last row and moves keyboard focus to the header', () => {
  const both = [...items, { seq: 7, kind: 'prompt' as const, text: 'Next' }, task(8, 'build', 'Check the package')]
  render(<ConversationView items={both} focus={5} />)
  fireEvent.click(screen.getByRole('button', { name: /^1 message · build/ }))
  const button = screen.getByRole('button', { name: 'Collapse 2 messages · docs' })
  expect(button.closest('[data-in-group]')).toBe(screen.getByText('And check the links').closest('[data-in-group]'))
  fireEvent.click(button)
  expect(screen.getByRole('button', { name: /^2 messages · docs/ })).toHaveFocus()
  expect(screen.queryByText('And check the links')).toBeNull()
  expect(screen.getByRole('button', { name: 'Collapse 1 message · build' })).toBeInTheDocument()
})

it('moves the single bottom control to the new last message of a growing group', () => {
  const current = items.slice(0, 4)
  const { rerender } = render(<ConversationView items={current} working />)
  fireEvent.click(screen.getByRole('button', { name: /^1 message · docs/ }))
  expect(screen.getByRole('button', { name: 'Collapse 1 message · docs' })).toBeInTheDocument()
  rerender(<ConversationView items={[...current, task(5, 'build', 'Ready for review')]} working />)
  const [button] = screen.getAllByRole('button', { name: /^Collapse / })
  expect(screen.getAllByRole('button', { name: /^Collapse / })).toHaveLength(1)
  expect(button?.closest('[data-in-group]')).toContainElement(screen.getByText('Ready for review'))
})
