import { render, screen } from '@testing-library/react'
import { expect, it } from 'vitest'
import { Button, SMALL_HIT } from './button'

it('renders an accessible button with variant classes', () => {
  render(<Button variant="approve">Yes</Button>)
  const button = screen.getByRole('button', { name: 'Yes' })
  expect(button).toHaveAttribute('type', 'button')
  expect(button.className).toContain('bg-success')
})

it('a small text button carries its 40 px hit box on a touch screen, and keeps it with a className', () => {
  render(
    <>
      <Button size="xs" variant="ghost">
        Send now
      </Button>
      <Button size="xs" variant="link" className="h-auto px-0">
        Retry
      </Button>
      <Button size={null} variant="link">
        Start again
      </Button>
      <Button size="sm">Cancel</Button>
    </>,
  )
  for (const name of ['Send now', 'Retry', 'Start again']) {
    const classes = screen.getByRole('button', { name }).className.split(/\s+/)
    for (const c of SMALL_HIT.split(' ')) expect(classes).toContain(c)
    expect(classes).toContain('pointer-coarse:after:h-10') // 40 px high
    expect(classes).toContain('pointer-coarse:after:min-w-10') // at least 40 px wide
    expect(classes.every((c) => !c.startsWith('after:'))).toBe(true) // only with a coarse pointer: a mouse's is unchanged
  }
  expect(screen.getByRole('button', { name: 'Cancel' }).className).not.toContain('pointer-coarse:after:')
})
