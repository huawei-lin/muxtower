import { fireEvent, render, screen } from '@testing-library/react'
import { Bell, Monitor } from 'lucide-react'
import { expect, it, vi } from 'vitest'
import { AvatarTile, isAvatarPress } from './avatar-tile'
import { IconChip, IconTag } from './icon-chip'
import { StatusSquare } from './status-icon'

it('IconChip: an icon named by its words, which it holds to open into, and no stop of its own', () => {
  render(<IconChip icon={Bell} label="Only when it needs me" />)
  const chip = screen.getByRole('img', { name: 'Only when it needs me' })
  expect(chip).not.toHaveAttribute('tabindex')
  expect(chip).toHaveTextContent('Only when it needs me')
  expect(chip).not.toHaveAttribute('data-open')
})

it('IconChip: a mouse click goes on to what is around it', () => {
  const around = vi.fn()
  render(
    <div onClick={around}>
      <IconChip icon={Bell} label="Bell" />
    </div>,
  )
  fireEvent.pointerDown(screen.getByRole('img'), { pointerType: 'mouse' })
  fireEvent.click(screen.getByRole('img'))
  expect(around).toHaveBeenCalledOnce()
})

it('IconTag: its word, with an icon', () => {
  render(<IconTag icon={Monitor}>build-box</IconTag>)
  expect(screen.getByText('build-box')).toBeInTheDocument()
})

it('AvatarTile: a picture without a bar; with one, a target named by it (never focusable), told apart by isAvatarPress', () => {
  const { rerender } = render(<AvatarTile corner={<StatusSquare state="busy" />}>A</AvatarTile>)
  expect(screen.getByRole('img', { name: 'Working' })).toBeInTheDocument()
  expect(document.querySelector('[data-avatar-target]')).toBeNull()
  rerender(
    <AvatarTile corner={<StatusSquare state="idle" unread />} bar={{ value: 86, tone: 'warning', label: 'Context 86% of 400k' }}>
      <span data-testid="mark">A</span>
    </AvatarTile>,
  )
  expect(screen.getByRole('img', { name: 'Finished, unread' })).toBeInTheDocument()
  const target = screen.getByRole('img', { name: 'Context 86% of 400k' })
  expect(target).not.toHaveAttribute('tabindex')
  expect(screen.queryByRole('button')).toBeNull()
  expect(isAvatarPress(screen.getByTestId('mark'))).toBe(true)
  expect(isAvatarPress(document.body)).toBe(false)
})

it('StatusSquare: a glyph only where the state needs you; busy pulses', () => {
  const { rerender } = render(<StatusSquare state="idle" />)
  expect(screen.getByRole('img', { name: 'Idle' }).querySelector('svg')).toBeNull()
  for (const [state, name] of [
    ['needs_permission', 'Needs approval'],
    ['needs_answer', 'Has a question'],
    ['error', 'Error'],
  ] as const) {
    rerender(<StatusSquare state={state} />)
    expect(screen.getByRole('img', { name }).querySelector('svg')).not.toBeNull()
  }
  rerender(<StatusSquare state="busy" />)
  const busy = screen.getByRole('img', { name: 'Working' })
  expect(busy.querySelector('svg')).toBeNull()
  expect(busy.className).toContain('motion-safe:animate-pulse')
})
