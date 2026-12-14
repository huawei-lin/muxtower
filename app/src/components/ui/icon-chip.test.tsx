import { fireEvent, render, screen } from '@testing-library/react'
import { Bell, Monitor } from 'lucide-react'
import { expect, it, vi } from 'vitest'
import { AvatarTile } from './avatar-tile'
import { IconChip, IconTag } from './icon-chip'
import { StatusSquare } from './status-icon'

it('IconChip: an icon named by its words, which it holds to open into, and focusable', () => {
  render(<IconChip icon={Bell} label="Only when it needs me" />)
  const chip = screen.getByRole('img', { name: 'Only when it needs me' })
  expect(chip).toHaveAttribute('tabindex', '0')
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

it('AvatarTile: a picture without a bar; with one, a button named by it whose press stays its own', () => {
  const { rerender } = render(<AvatarTile corner={<StatusSquare state="busy" />}>A</AvatarTile>)
  expect(screen.queryByRole('button')).toBeNull()
  expect(screen.getByRole('img', { name: 'Working' })).toBeInTheDocument()
  const around = vi.fn()
  const press = vi.fn()
  rerender(
    <div onClick={around}>
      <AvatarTile
        corner={<StatusSquare state="idle" unread />}
        bar={{ value: 86, tone: 'warning', label: 'Context 86% of 400k' }}
        onPress={press}
      >
        A
      </AvatarTile>
    </div>,
  )
  expect(screen.getByRole('img', { name: 'Finished, unread' })).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Context 86% of 400k' }))
  expect(press).toHaveBeenCalledOnce()
  expect(around).not.toHaveBeenCalled()
})
