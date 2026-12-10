import { fireEvent, render, screen } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import type { Session } from '@/lib/api/types'
import { wholeSession } from '@/fixtures/session'

const session = (fields: Partial<Session> = {}) => wholeSession({ id: 's1', name: 'Plan the launch', cwd: '/w', ...fields })
import { UnansweredNotice } from './unanswered'

it('says the agent ended the turn without answering, and Retry sends that message again once', () => {
  const retry = vi.fn()
  const asked = session({ unanswered: { text: 'What does this screenshot show?', at: '2026-10-18T10:00:00Z', images: 0 } })
  render(<UnansweredNotice session={asked} onRetry={retry} />)
  expect(screen.getByText('No reply: the agent ended the turn without answering.')).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Retry' }))
  expect(retry).toHaveBeenCalledWith('What does this screenshot show?')
  expect(screen.queryByText(/No reply/)).toBeNull()
})

it('shows nothing for a turn that was answered, and no Retry where nothing can be sent', () => {
  const { container } = render(<UnansweredNotice session={session()} onRetry={vi.fn()} />)
  expect(container).toBeEmptyDOMElement()
  render(<UnansweredNotice session={session({ unanswered: { text: 'hi', images: 1 } })} />)
  expect(screen.getByText(/No reply/)).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Retry' })).toBeNull()
})

it('says Retry sends the text only when the message had a picture', () => {
  const retry = vi.fn()
  const { rerender } = render(<UnansweredNotice session={session({ unanswered: { text: 'hi', images: 1 } })} onRetry={retry} />)
  expect(screen.getByText(/Retry sends the text only; add the picture again\./)).toBeInTheDocument()
  rerender(<UnansweredNotice session={session({ unanswered: { text: 'hi', images: 0 } })} onRetry={retry} />)
  expect(screen.queryByText(/add the picture again/)).toBeNull()
})

it('never offers Retry for a slash command, which asks the agent for no reply', () => {
  const retry = vi.fn()
  const { rerender } = render(<UnansweredNotice session={session({ unanswered: { text: '/compact', images: 0 } })} onRetry={retry} />)
  expect(screen.getByText(/No reply/)).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Retry' })).toBeNull()
  rerender(<UnansweredNotice session={session({ unanswered: { text: '/model opus', images: 1 } })} onRetry={retry} />)
  expect(screen.queryByRole('button', { name: 'Retry' })).toBeNull()
  expect(screen.queryByText(/add the picture again/)).toBeNull()
  // A path is a message: Retry as for any other.
  rerender(<UnansweredNotice session={session({ unanswered: { text: '/etc/hosts is empty, why?', images: 0 } })} onRetry={retry} />)
  fireEvent.click(screen.getByRole('button', { name: 'Retry' }))
  expect(retry).toHaveBeenCalledWith('/etc/hosts is empty, why?')
})
